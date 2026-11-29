"""Calculs affichés par le dashboard. Tout vient de la base (opérations, cours,
battements) : rien n'est inventé ; quand une donnée manque, on l'écrit.

Définitions :
- SOLDE TOTAL = cash du compte espèces + valeur des actions au dernier cours connu.
- Apports = dépôts - retraits.
- P&L net = solde total - apports (après frais et impôts).
- P&L brut = P&L net + frais + impôts + droits de garde payés (avant charges).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.engine import Engine

from .calendrier import Calendrier, CalendrierNonVerifie
from .db import barres, battements, indices
from .temps import vers_casa

AGENTS_ATTENDUS = ("worker", "scout", "coordinateur")
AGENTS_A_LA_DEMANDE = {"lab"}          # travaillent ponctuellement : pas d'alerte de silence


def _jour(o: dict) -> date:
    return vers_casa(datetime.fromisoformat(o["horodatage_utc"])).date()


def _charges(o: dict) -> float:
    c = (o.get("frais") or 0) + (o.get("impots") or 0)
    if o["type"] in {"FRAIS", "DROITS_GARDE"}:
        c += -o["montant"]
    return c


def _apport(o: dict) -> float:
    return o["montant"] if o["type"] in {"DEPOT", "RETRAIT"} else 0.0


# --- historique des opérations -------------------------------------------
def operations_enrichies(ops: list[dict]) -> list[dict]:
    """Ajoute à chaque opération (ordre chronologique) le solde espèces après
    l'opération et, pour une vente, le gain ou la perte réalisé net."""
    res, cash, pos = [], 0.0, {}
    for o in sorted(ops, key=lambda x: x["id"]):
        o = dict(o)
        cash = round(cash + o["montant"], 2)
        o["solde_apres"] = cash
        o["pnl_realise"] = None
        t = o.get("ticker")
        if o["type"] == "ACHAT":
            q, cout = pos.get(t, (0, 0.0))
            pos[t] = (q + o["quantite"], cout + (-o["montant"]))
        elif o["type"] == "VENTE":
            q, cout = pos[t]
            cout_vendu = cout * o["quantite"] / q
            o["pnl_realise"] = round(o["montant"] - cout_vendu, 2)
            reste = q - o["quantite"]
            pos[t] = (reste, cout - cout_vendu) if reste else (0, 0.0)
        o["jour_casa"] = _jour(o)
        res.append(o)
    return res


# --- cours -----------------------------------------------------------------
def dernier_cours(moteur: Engine, ticker: str, jusqu_au: date | None = None) -> dict | None:
    q = select(barres).where(barres.c.ticker == ticker, barres.c.cloture.is_not(None))
    if jusqu_au:
        q = q.where(barres.c.seance <= jusqu_au)
    with moteur.connect() as c:
        r = c.execute(q.order_by(barres.c.seance.desc()).limit(1)).mappings().first()
    return dict(r) if r else None


def derniere_maj_cours(moteur: Engine) -> dict | None:
    with moteur.connect() as c:
        r = c.execute(select(barres.c.recupere_le_utc, barres.c.source, barres.c.seance)
                      .order_by(barres.c.recupere_le_utc.desc(), barres.c.seance.desc()).limit(1)).mappings().first()
    return dict(r) if r else None


# --- courbe de valeur ---------------------------------------------------------
@dataclass
class Point:
    jour: date
    valeur: float | None       # None = un cours manque : on n'affiche pas une valeur fausse
    apports: float
    charges: float
    cash: float


def courbe_valeur(moteur: Engine, ops: list[dict], cal: Calendrier, fin: date) -> list[Point]:
    if not ops:
        return []
    debut = min(_jour(o) for o in ops)
    jours = [debut]
    j = debut + timedelta(days=1)
    while j <= fin:
        try:
            if cal.est_jour_de_seance(j):
                jours.append(j)
        except CalendrierNonVerifie:
            break
        j += timedelta(days=1)
    points = []
    for d in jours:
        du_jour = [o for o in ops if _jour(o) <= d]
        cash = sum(o["montant"] for o in du_jour)
        qtes: dict[str, int] = {}
        for o in du_jour:
            if o["type"] == "ACHAT":
                qtes[o["ticker"]] = qtes.get(o["ticker"], 0) + o["quantite"]
            elif o["type"] == "VENTE":
                qtes[o["ticker"]] -= o["quantite"]
        valeur: float | None = cash
        for t, q in qtes.items():
            if q == 0:
                continue
            dc = dernier_cours(moteur, t, d)
            if dc is None:
                valeur = None
                break
            valeur += q * dc["cloture"]
        points.append(Point(d, round(valeur, 2) if valeur is not None else None,
                            round(sum(_apport(o) for o in du_jour), 2),
                            round(sum(_charges(o) for o in du_jour), 2), round(cash, 2)))
    return points


def _pnl_entre(a: Point | None, b: Point) -> tuple[float | None, float | None]:
    if b.valeur is None or (a is not None and a.valeur is None):
        return None, None
    va, apa, cha = (a.valeur, a.apports, a.charges) if a else (0.0, 0.0, 0.0)
    net = (b.valeur - va) - (b.apports - apa)
    return round(net, 2), round(net + (b.charges - cha), 2)


def pnl(courbe: list[Point]) -> dict:
    vide = {k: None for k in ("jour_net", "jour_brut", "semaine_net", "semaine_brut", "total_net", "total_brut")}
    if not courbe:
        return vide
    dernier = courbe[-1]
    res = dict(vide)
    res["total_net"], res["total_brut"] = _pnl_entre(None, dernier)
    if len(courbe) >= 2:
        res["jour_net"], res["jour_brut"] = _pnl_entre(courbe[-2], dernier)
    lundi = dernier.jour - timedelta(days=dernier.jour.weekday())
    avant = [p for p in courbe if p.jour < lundi]
    res["semaine_net"], res["semaine_brut"] = _pnl_entre(avant[-1] if avant else None, dernier)
    return res


def drawdown(valeurs: list[float | None]) -> dict:
    """Plus forte baisse depuis un sommet (en %), et baisse actuelle depuis le dernier sommet."""
    sommet, max_dd, actuel = None, 0.0, 0.0
    for v in valeurs:
        if v is None:
            continue
        sommet = v if sommet is None else max(sommet, v)
        actuel = (sommet - v) / sommet * 100 if sommet else 0.0
        max_dd = max(max_dd, actuel)
    return {"max_pct": round(max_dd, 2), "actuel_pct": round(actuel, 2)}


def comparaison_masi(moteur: Engine, debut: date, code: str = "MASI") -> dict | None:
    with moteur.connect() as c:
        rows = c.execute(select(indices).where(indices.c.code == code, indices.c.seance >= debut)
                         .order_by(indices.c.seance)).mappings().all()
    if len(rows) < 2:
        return {"disponible": False, "points": len(rows),
                "depuis": rows[0]["seance"] if rows else None}
    a, b = rows[0], rows[-1]
    return {"disponible": True, "depuis": a["seance"], "jusqu_au": b["seance"],
            "variation_pct": round((b["valeur"] / a["valeur"] - 1) * 100, 2), "source": b["source"]}


# --- agents ------------------------------------------------------------------
def etat_agents(moteur: Engine, maintenant: datetime, silence_min: int) -> list[dict]:
    with moteur.connect() as c:
        rows = {r["agent"]: dict(r) for r in c.execute(select(battements)).mappings()}
    res = []
    for agent in sorted(set(AGENTS_ATTENDUS) | set(rows)):
        r = rows.get(agent)
        if r is None:
            res.append({"agent": agent, "etat": "rouge", "dernier_utc": None,
                        "message": "Aucun battement : agent jamais démarré."})
            continue
        dernier = datetime.fromisoformat(r["dernier_utc"])
        minutes = (maintenant - dernier).total_seconds() / 60
        etat, message = r["etat"], r["message"]
        if agent in AGENTS_A_LA_DEMANDE:
            message = f"(à la demande) {message}"
        elif minutes > silence_min:
            etat = "rouge"
            message = f"SILENCIEUX depuis {minutes / 60:.1f} h (dernier message : {r['message']})"
        res.append({"agent": agent, "etat": etat, "dernier_utc": dernier, "message": message})
    return res

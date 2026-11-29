"""TICKET — transforme un trade approuvé par Shield ET par moi en ticket d'ordre
clair à saisir dans BK Bourse, puis enregistre l'exécution que je confirme.

Règles :
- une proposition n'est jamais exécutée sans mon accord (sauf la VENTE au STOP,
  qui faisait partie du plan approuvé : le ticket est prêt, je reste celui qui saisit) ;
- tant que l'exécution n'est pas confirmée, la position N'EXISTE PAS ;
- deux tickets identiques ouverts ne peuvent pas coexister ;
- en mode PAPER, c'est le bot qui « exécute » à partir des cours officiels du jour.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import insert, select, update
from sqlalchemy.engine import Engine

from ..calendrier import Calendrier
from ..db import barres, confirmations, journaliser, propositions, signaux, tickets
from ..frais import frais_ordre
from ..mode import MENTION_PAPER
from ..portefeuille import OperationRefusee, Portefeuille
from ..temps import iso_utc
from .. import vues
from .shield import Proposition, controler, systeme_suspendu
from ..marche import DEVISE

NOM = "ticket"
STATUTS_FINAUX = {"EXECUTE", "PARTIEL", "NON_EXECUTE", "ANNULE", "EXPIRE"}


class ConfirmationRefusee(Exception):
    pass


@dataclass
class Contexte:
    moteur: Engine
    regles: dict
    cal: Calendrier
    pf: Portefeuille
    mode: str = "PAPER"

    def nom(self, t: str) -> str:
        return {a["ticker"]: a["nom"] for a in self.regles.get("actions_surveillees") or []}.get(t, t)


def _jeu(ctx: Contexte) -> dict:
    return ctx.regles["sorties_a_tester"][ctx.regles["tickets"]["jeu_de_sortie_actif"]]


def _capital(ctx: Contexte) -> float:
    pos = ctx.pf.positions()
    return ctx.pf.cash_total() + sum(
        p.quantite * (vues.dernier_cours(ctx.moteur, t) or {}).get("cloture", p.prix_revient) for t, p in pos.items())


# --- 1. propositions ---------------------------------------------------------
def creer_propositions_achat(ctx: Contexte, seance: date, quand: datetime) -> list[int]:
    """Une proposition par valeur ayant au moins un signal ACTIF à la séance donnée."""
    with ctx.moteur.connect() as c:
        sigs = [dict(r) for r in c.execute(select(signaux).where(
            signaux.c.seance == seance, signaux.c.statut == "actif")).mappings()]
    par_ticker: dict[str, list[dict]] = {}
    for s in sigs:
        par_ticker.setdefault(s["ticker"], []).append(s)
    ids = []
    jeu = _jeu(ctx)
    for t, ss in par_ticker.items():
        if t in ctx.pf.positions():
            continue
        cours = ss[0]["cours"]
        limite = round(cours * (1 + ctx.regles["tickets"]["marge_prix_limite_pct"] / 100), ctx.cal.decimales_prix)
        stop = round(limite * (1 + jeu["stop_pct"] / 100), ctx.cal.decimales_prix)
        objectif = round(limite * (1 + jeu["objectif_gain_pct"] / 100), ctx.cal.decimales_prix) if jeu.get("objectif_gain_pct") else None
        q = _taille_avec_frais(ctx, limite, stop)
        regle = " + ".join(sorted(s["regle"] for s in ss)) + f" · sortie {ctx.regles['tickets']['jeu_de_sortie_actif']}"
        raison = ss[0]["raison"].split(" BLOQUÉ")[0]
        ids.append(_enregistrer_proposition(ctx, Proposition(t, "ACHAT", q, limite, stop, ss[0]["seance_visee"], regle),
                                            objectif, raison, quand, signal_id=ss[0]["id"]))
    return ids


def _taille_avec_frais(ctx: Contexte, prix: float, stop: float) -> int:
    budget = _capital(ctx) * ctx.regles["risque"]["risque_par_trade_pct"] / 100
    q = int(budget // (prix - stop)) if prix > stop else 0
    while q >= 1:
        risque = q * (prix - stop) + frais_ordre(q * prix, ctx.regles["frais"])["total"] \
            + frais_ordre(q * stop, ctx.regles["frais"])["total"]
        if risque <= budget:
            break
        q -= 1
    return q


def _enregistrer_proposition(ctx: Contexte, prop: Proposition, objectif, raison: str, quand: datetime,
                             signal_id=None, statut_force: str | None = None) -> int:
    with ctx.moteur.connect() as c:
        deja = c.execute(select(propositions.c.id).where(
            propositions.c.ticker == prop.ticker, propositions.c.sens == prop.sens,
            propositions.c.seance_visee == prop.seance_visee, propositions.c.regle == prop.regle)).first()
    if deja:
        return deja[0]
    if prop.quantite < 1:
        verdict_ok, controles, rm, rp, rg = False, [("Taille", False,
            "moins d'1 action possible avec 1 % de risque : capital trop petit pour ce prix et ce stop")], None, None, None
    else:
        v = controler(ctx.moteur, ctx.regles, ctx.cal, ctx.pf, prop, quand, ctx.mode)
        verdict_ok, controles, rm, rp, rg = v.ok, v.controles, v.risque_mad, v.risque_pct, v.risque_gap_mad
    expire = ctx.cal.heure_vers_utc(prop.seance_visee, ctx.regles["approbation"]["expiration_heure"])
    statut = statut_force or ("EN_ATTENTE" if verdict_ok else "BLOQUEE")
    with ctx.moteur.begin() as c:
        r = c.execute(insert(propositions).values(
            cree_le_utc=iso_utc(quand), signal_id=signal_id, ticker=prop.ticker, sens=prop.sens,
            quantite=max(prop.quantite, 0), prix_limite=prop.prix_limite, stop=prop.stop, objectif=objectif,
            seance_visee=prop.seance_visee, expire_le_utc=iso_utc(expire), regle=prop.regle, raison=raison,
            statut=statut, verdict_shield=json.dumps(controles, ensure_ascii=False),
            risque_mad=rm, risque_pct=rp, risque_gap_mad=rg))
        pid = r.inserted_primary_key[0]
    journaliser(ctx.moteur, quand, NOM, "proposition",
                f"Proposition #{pid} : {prop.sens} {prop.quantite} {prop.ticker} à {prop.prix_limite} {DEVISE} "
                f"pour le {prop.seance_visee:%d/%m/%Y} — {statut}.", ticker=prop.ticker)
    return pid


# --- 2. décision (approuver / refuser) ---------------------------------------------
def decider(ctx: Contexte, pid: int, approuve: bool, quand: datetime, par: str) -> str:
    with ctx.moteur.connect() as c:
        p = c.execute(select(propositions).where(propositions.c.id == pid)).mappings().first()
    if p is None:
        return "Proposition inconnue."
    if p["statut"] != "EN_ATTENTE":
        return f"Proposition #{pid} déjà {p['statut']} : rien n'est fait."
    if quand >= datetime.fromisoformat(p["expire_le_utc"]):
        _maj_prop(ctx, pid, "EXPIREE", quand, "délai")
        return f"Proposition #{pid} EXPIRÉE : trop tard pour la séance du {p['seance_visee']:%d/%m/%Y}."
    if not approuve:
        _maj_prop(ctx, pid, "REFUSEE", quand, par)
        journaliser(ctx.moteur, quand, NOM, "refus", f"Proposition #{pid} refusée par {par}.", ticker=p["ticker"])
        return f"Proposition #{pid} refusée. Rien ne sera fait."
    # Shield revérifie au moment de l'accord (les conditions ont pu changer)
    prop = Proposition(p["ticker"], p["sens"], p["quantite"], p["prix_limite"], p["stop"], p["seance_visee"], p["regle"])
    v = controler(ctx.moteur, ctx.regles, ctx.cal, ctx.pf, prop, quand, ctx.mode)
    if not v.ok:
        _maj_prop(ctx, pid, "BLOQUEE", quand, "Shield")
        return "Shield bloque au moment de l'accord : " + " ; ".join(v.raisons_blocage)
    _maj_prop(ctx, pid, "APPROUVEE", quand, par)
    tid = _creer_ticket(ctx, dict(p), quand)
    journaliser(ctx.moteur, quand, NOM, "approbation", f"Proposition #{pid} approuvée par {par} → ticket #{tid}.",
                ticker=p["ticker"])
    return f"Proposition #{pid} approuvée. Ticket #{tid} prêt."


def _maj_prop(ctx, pid, statut, quand, par):
    with ctx.moteur.begin() as c:
        c.execute(update(propositions).where(propositions.c.id == pid).values(
            statut=statut, decide_le_utc=iso_utc(quand), decide_par=par))


def _creer_ticket(ctx: Contexte, p: dict, quand: datetime) -> int:
    montant = p["quantite"] * p["prix_limite"]
    frais = frais_ordre(montant, ctx.regles["frais"])
    total = montant + frais["total"] if p["sens"] == "ACHAT" else montant - frais["total"]
    fin_seance = ctx.cal.heure_vers_utc(p["seance_visee"], ctx.cal.horaires_du_jour(p["seance_visee"])["cloture"])
    entete = f"⚠️ {MENTION_PAPER} ⚠️\n" if ctx.mode == "PAPER" else ""
    lignes = [
        f"{entete}TICKET D'ORDRE — à saisir dans BK Bourse",
        f"Valeur : {ctx.nom(p['ticker'])} ({p['ticker']})",
        f"Sens : {p['sens']}",
        f"Quantité : {p['quantite']} action(s)",
        f"Type d'ordre : {ctx.regles['tickets']['type_ordre']}",
        f"Prix limite : {p['prix_limite']:.2f} {DEVISE}",
        f"Validité : {ctx.regles['tickets']['validite']} — séance du {p['seance_visee']:%d/%m/%Y} uniquement",
    ]
    if p.get("stop"):
        lignes.append(f"Stop prévu (surveillé par le bot, pas un ordre) : {p['stop']:.2f} {DEVISE}")
    lignes += [f"Montant total estimé frais compris : {total:.2f} {DEVISE} (frais estimés {frais['total']:.2f} {DEVISE}"
               + (", ESTIMATION" if frais["estimation"] else "") + ")",
               f"Raison : {p['raison']}"]
    with ctx.moteur.begin() as c:
        r = c.execute(insert(tickets).values(
            proposition_id=p["id"], cree_le_utc=iso_utc(quand), mode=ctx.mode, ticker=p["ticker"], sens=p["sens"],
            quantite=p["quantite"], prix_limite=p["prix_limite"], stop=p.get("stop"), seance_visee=p["seance_visee"],
            expire_le_utc=iso_utc(fin_seance), montant_estime=round(total, 2), frais_estimes=frais["total"],
            texte="\n".join(lignes), statut="A_SAISIR", quantite_executee=0))
        return r.inserted_primary_key[0]


# --- 3. confirmation d'exécution ----------------------------------------------------
def confirmer(ctx: Contexte, tid: int, statut: str, quantite: int, prix: float | None, frais: float | None,
              quand: datetime, source: str) -> str:
    if statut not in {"EXECUTE", "PARTIEL", "NON_EXECUTE", "ANNULE"}:
        raise ConfirmationRefusee(f"Statut inconnu : {statut}")
    with ctx.moteur.connect() as c:
        t = c.execute(select(tickets).where(tickets.c.id == tid)).mappings().first()
    if t is None:
        raise ConfirmationRefusee("Ticket inconnu.")
    if t["statut"] in STATUTS_FINAUX:
        raise ConfirmationRefusee(f"Ticket #{tid} déjà {t['statut']}.")
    op_id = None
    if statut in {"EXECUTE", "PARTIEL"}:
        if not isinstance(quantite, int) or quantite < 1 or quantite > t["quantite"]:
            raise ConfirmationRefusee(f"Quantité {quantite} impossible : le ticket porte sur {t['quantite']} actions.")
        if statut == "EXECUTE" and quantite != t["quantite"]:
            raise ConfirmationRefusee("« Exécuté » veut dire la quantité totale ; sinon choisis « Partiellement exécuté ».")
        if statut == "PARTIEL" and quantite == t["quantite"]:
            raise ConfirmationRefusee("Quantité totale : choisis « Exécuté ».")
        if prix is None or prix <= 0:
            raise ConfirmationRefusee("Prix d'exécution manquant.")
        if t["sens"] == "ACHAT" and prix > t["prix_limite"] * 1.0001:
            raise ConfirmationRefusee(f"Prix {prix} au-dessus de ta limite {t['prix_limite']} : impossible pour un "
                                      "ordre à cours limité. Faute de frappe ?")
        if t["sens"] == "VENTE" and prix < t["prix_limite"] * 0.9999:
            raise ConfirmationRefusee(f"Prix {prix} sous ta limite {t['prix_limite']} : impossible. Faute de frappe ?")
        if abs(prix / t["prix_limite"] - 1) > 0.10:
            raise ConfirmationRefusee(f"Prix {prix} à plus de 10 % de la limite {t['prix_limite']} : aberrant.")
        frais_reels = frais if frais is not None else frais_ordre(quantite * prix, ctx.regles["frais"])["total"]
        if frais_reels < 0 or frais_reels > quantite * prix * 0.05 + 100:
            raise ConfirmationRefusee(f"Frais {frais_reels} {DEVISE} aberrants.")
        raison = f"Ticket #{tid} ({statut.lower()}) — {source}"
        try:
            if t["sens"] == "ACHAT":
                op_id = ctx.pf.acheter(t["ticker"], quantite, prix, frais_reels, quand, raison, source)
            else:
                pos = ctx.pf.positions().get(t["ticker"])
                pv = quantite * prix - frais_reels - (pos.prix_revient * quantite if pos else 0)
                impot = round(max(0.0, pv) * ctx.regles["fiscalite"]["plus_values_actions_cotees_pct"] / 100, 2)
                op_id = ctx.pf.vendre(t["ticker"], quantite, prix, frais_reels, impot, quand, raison, source)
        except OperationRefusee as e:
            raise ConfirmationRefusee(str(e)) from e
    with ctx.moteur.begin() as c:
        c.execute(insert(confirmations).values(horodatage_utc=iso_utc(quand), ticket_id=tid, statut=statut,
                                               quantite=quantite if op_id else 0, prix=prix, frais=frais,
                                               source=source, operation_id=op_id))
        c.execute(update(tickets).where(tickets.c.id == tid).values(
            statut=statut, quantite_executee=quantite if op_id else 0))
    msg = f"Ticket #{tid} {t['sens']} {t['ticker']} : {statut}" + (f", {quantite} à {prix} {DEVISE}." if op_id else ".")
    journaliser(ctx.moteur, quand, NOM, "execution", msg, ticker=t["ticker"])
    return msg


# --- 4. expirations -----------------------------------------------------------------
def expirer(ctx: Contexte, quand: datetime) -> list[str]:
    msgs = []
    with ctx.moteur.begin() as c:
        for p in c.execute(select(propositions).where(propositions.c.statut == "EN_ATTENTE")).mappings().all():
            if quand >= datetime.fromisoformat(p["expire_le_utc"]):
                c.execute(update(propositions).where(propositions.c.id == p["id"]).values(
                    statut="EXPIREE", decide_le_utc=iso_utc(quand), decide_par="délai"))
                msgs.append(f"Proposition #{p['id']} ({p['ticker']}) expirée sans réponse : rien n'est fait.")
        for t in c.execute(select(tickets).where(tickets.c.statut == "A_SAISIR")).mappings().all():
            if quand >= datetime.fromisoformat(t["expire_le_utc"]) and t["mode"] == "REEL":
                c.execute(update(tickets).where(tickets.c.id == t["id"]).values(statut="EXPIRE"))
                msgs.append(f"Ticket #{t['id']} ({t['ticker']}) expiré sans confirmation : la position N'EXISTE PAS "
                            "pour le bot. Si tu as quand même passé l'ordre, confirme-le dans le dashboard.")
    for m in msgs:
        journaliser(ctx.moteur, quand, NOM, "expiration", m)
    return msgs


# --- 5. mode PAPER : exécution simulée sur les cours officiels ------------------------------
def executer_paper(ctx: Contexte, seance: date, quand: datetime) -> list[str]:
    """Après la clôture : un ticket PAPER est exécuté si le cours officiel du jour a touché la limite."""
    msgs = []
    with ctx.moteur.connect() as c:
        ouverts = c.execute(select(tickets).where(tickets.c.statut == "A_SAISIR", tickets.c.mode == "PAPER",
                                                  tickets.c.seance_visee == seance)).mappings().all()
    for t in ouverts:
        with ctx.moteur.connect() as c:
            b = c.execute(select(barres).where(barres.c.ticker == t["ticker"], barres.c.seance == seance)).mappings().first()
        src = "simulation PAPER sur cours officiels"
        if b is None or b["cloture"] is None or (b["volume_mad"] or 0) <= 0:
            msgs.append(confirmer(ctx, t["id"], "NON_EXECUTE", 0, None, None, quand, src + " (pas d'échange)"))
            continue
        bas = b["plus_bas"] if b["plus_bas"] is not None else b["cloture"]       # clôtures seules : prudence
        haut = b["plus_haut"] if b["plus_haut"] is not None else b["cloture"]
        ouv = b["ouverture"] if b["ouverture"] is not None else b["cloture"]
        if t["sens"] == "ACHAT" and bas <= t["prix_limite"]:
            prix = min(ouv, t["prix_limite"])
        elif t["sens"] == "VENTE" and haut >= t["prix_limite"]:
            prix = max(ouv, t["prix_limite"])
        else:
            msgs.append(confirmer(ctx, t["id"], "NON_EXECUTE", 0, None, None, quand, src + " (limite non atteinte)"))
            continue
        q = min(t["quantite"], int(b["quantite"] or 0)) if b["quantite"] else t["quantite"]
        statut = "EXECUTE" if q == t["quantite"] else "PARTIEL"
        try:
            msgs.append(confirmer(ctx, t["id"], statut, q, prix, None, quand, src))
        except ConfirmationRefusee as e:
            msgs.append(confirmer(ctx, t["id"], "NON_EXECUTE", 0, None, None, quand, f"{src} (refusé : {e})"))
    return msgs


# --- 6. stops : surveillance et ticket de vente prêt --------------------------------------
def plans_positions(ctx: Contexte) -> dict[str, dict]:
    """Stop/objectif/date d'entrée de chaque position, d'après le dernier ticket d'achat exécuté."""
    plans = {}
    with ctx.moteur.connect() as c:
        rows = c.execute(select(tickets, propositions.c.objectif).join(
            propositions, propositions.c.id == tickets.c.proposition_id).where(
            tickets.c.sens == "ACHAT", tickets.c.statut.in_(["EXECUTE", "PARTIEL"])).order_by(tickets.c.id)).mappings()
        for r in rows:
            plans[r["ticker"]] = {"stop": r["stop"], "objectif": r["objectif"], "entree": r["seance_visee"]}
    return {t: plans[t] for t in ctx.pf.positions() if t in plans}


def verifier_stops(ctx: Contexte, cours: dict[str, float], quand: datetime) -> list[str]:
    """Stop touché => ticket de VENTE prêt immédiatement (pas besoin d'approbation : le stop faisait partie
    du plan que j'ai approuvé). Renvoie les alertes urgentes."""
    alertes = []
    try:
        seance = ctx.cal.seance_suivante(ctx.cal.local(quand).date()) if ctx.cal.local(quand).strftime("%H:%M") >= \
            ctx.cal.horaires_du_jour(ctx.cal.local(quand).date())["cloture"] or not ctx.cal.est_jour_de_seance(ctx.cal.local(quand).date()) \
            else ctx.cal.local(quand).date()
    except Exception as e:  # calendrier inconnu : on alerte quand même
        seance, _ = None, e
    for t, plan in plans_positions(ctx).items():
        c = cours.get(t)
        if c is None or plan["stop"] is None or c > plan["stop"]:
            continue
        pos = ctx.pf.positions()[t]
        alerte = (f"🚨 STOP TOUCHÉ sur {ctx.nom(t)} ({t}) : cours {c} {DEVISE} ≤ stop {plan['stop']} {DEVISE}. "
                  f"Vends {pos.quantite} action(s) MAINTENANT.")
        if seance is not None:
            with ctx.moteur.connect() as cx:
                deja = cx.execute(select(tickets.c.id).where(tickets.c.ticker == t, tickets.c.sens == "VENTE",
                                                             tickets.c.statut == "A_SAISIR")).first()
            if not deja:
                limite = round(c * 0.99, ctx.cal.decimales_prix)    # légèrement sous le cours pour être exécuté
                prop = Proposition(t, "VENTE", pos.quantite, limite, None, seance, "stop")
                pid = _enregistrer_proposition(ctx, prop, None, f"Stop {plan['stop']} {DEVISE} touché (cours {c} {DEVISE})",
                                               quand, statut_force="APPROUVEE")
                with ctx.moteur.connect() as cx:
                    p = dict(cx.execute(select(propositions).where(propositions.c.id == pid)).mappings().first())
                tid = _creer_ticket(ctx, p, quand)
                alerte += f" Ticket de vente #{tid} prêt (limite {limite} {DEVISE})."
        alertes.append(alerte)
        journaliser(ctx.moteur, quand, NOM, "stop", alerte, ticker=t)
    return alertes


def propositions_sortie(ctx: Contexte, seance: date, quand: datetime) -> list[int]:
    """Après la clôture : objectif atteint ou durée maximale dépassée => proposition de VENTE
    (à approuver). Le stop, lui, est traité par verifier_stops (ticket prêt immédiatement)."""
    jeu = _jeu(ctx)
    ids = []
    try:
        suivante = ctx.cal.seance_suivante(seance)
    except Exception:
        return ids
    for t, plan in plans_positions(ctx).items():
        b = vues.dernier_cours(ctx.moteur, t, seance)
        if b is None or b["seance"] != seance:
            continue
        motif = None
        haut = b["plus_haut"] if b["plus_haut"] is not None else b["cloture"]
        if plan["objectif"] and haut >= plan["objectif"]:
            motif = f"objectif {plan['objectif']} {DEVISE} atteint (plus haut connu du jour {haut} {DEVISE})"
        elif (seance - plan["entree"]).days >= jeu["duree_max_semaines"] * 7:
            motif = f"durée maximale de {jeu['duree_max_semaines']} semaines atteinte"
        if motif:
            pos = ctx.pf.positions()[t]
            prop = Proposition(t, "VENTE", pos.quantite, round(b["cloture"] * 0.99, ctx.cal.decimales_prix), None, suivante, "sortie")
            ids.append(_enregistrer_proposition(ctx, prop, None, f"Vente proposée : {motif}.", quand))
    return ids

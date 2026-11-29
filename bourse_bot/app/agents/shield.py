"""SHIELD — le gardien. Il a toujours le dernier mot. Code déterministe, SANS IA.

Il vérifie chaque proposition (achat ou vente) contre mes règles chiffrées,
peut tout suspendre (kill switch, limites de pertes), et rien ne redémarre
sans mon accord explicite.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.engine import Engine

from ..calendrier import Calendrier, CalendrierNonVerifie
from ..db import etat_systeme, journaliser, propositions, tickets
from ..frais import frais_ordre
from ..portefeuille import Portefeuille
from ..temps import iso_utc
from .. import vues
from ..marche import DEVISE

NOM = "shield"
KILL_SWITCH = "kill_switch"
SUSPENSION = "suspension_limites"
SEUIL_GAP_PCT = 6.0          # seuil de variation le plus bas (fixing) : scénario de gap


@dataclass
class Proposition:
    ticker: str
    sens: str                      # ACHAT | VENTE
    quantite: int
    prix_limite: float
    stop: float | None
    seance_visee: date
    regle: str
    instrument: str = "action"
    bourse: str = "BVC"


@dataclass
class Verdict:
    ok: bool
    controles: list[tuple[str, bool, str]] = field(default_factory=list)
    risque_mad: float | None = None
    risque_pct: float | None = None
    risque_gap_mad: float | None = None

    @property
    def raisons_blocage(self) -> list[str]:
        return [f"{n} : {d}" for n, ok, d in self.controles if not ok]


# --- état du système (kill switch, suspension) ------------------------------
def lire_etat(moteur: Engine, cle: str) -> dict | None:
    with moteur.connect() as c:
        r = c.execute(select(etat_systeme).where(etat_systeme.c.cle == cle)).mappings().first()
    return dict(r) if r and r["valeur"] == "actif" else None


def ecrire_etat(moteur: Engine, cle: str, actif: bool, motif: str, quand: datetime, par: str) -> None:
    with moteur.begin() as c:
        c.execute(etat_systeme.delete().where(etat_systeme.c.cle == cle))
        c.execute(etat_systeme.insert().values(cle=cle, valeur="actif" if actif else "inactif",
                                               motif=motif, maj_utc=iso_utc(quand)))
    action = "ACTIVÉ" if actif else "désactivé"
    journaliser(moteur, quand, NOM, cle, f"{cle.replace('_', ' ')} {action} par {par} : {motif}")


def systeme_suspendu(moteur: Engine) -> str | None:
    for cle, lib in ((KILL_SWITCH, "ARRÊT D'URGENCE actif"), (SUSPENSION, "Suspension après limite de pertes")):
        e = lire_etat(moteur, cle)
        if e:
            return f"{lib} ({e['motif']}) — rien ne repart sans ton accord."
    return None


# --- limites de pertes ------------------------------------------------------------
def verifier_limites_pertes(moteur: Engine, regles: dict, cal: Calendrier, pf: Portefeuille,
                            quand: datetime) -> str | None:
    """Renvoie la raison si une limite est franchie (et active la suspension)."""
    lim = regles["limites_shield"]
    aujourd_hui = cal.local(quand).date()
    ops = pf.operations()
    courbe = vues.courbe_valeur(moteur, ops, cal, aujourd_hui)
    raison = None
    if len(courbe) >= 2 and None not in (courbe[-1].valeur, courbe[-2].valeur):
        p = vues.pnl(courbe)
        base_jour = courbe[-2].valeur
        if p["jour_net"] is not None and base_jour and p["jour_net"] / base_jour * 100 <= lim["perte_max_jour_pct"]:
            raison = f"perte du jour {p['jour_net'] / base_jour * 100:.2f} % ≤ {lim['perte_max_jour_pct']} %"
        lundi = aujourd_hui - timedelta(days=aujourd_hui.weekday())
        avant = [x for x in courbe if x.jour < lundi]
        base_sem = avant[-1].valeur if avant else courbe[0].apports
        if not raison and p["semaine_net"] is not None and base_sem and \
                p["semaine_net"] / base_sem * 100 <= lim["perte_max_semaine_pct"]:
            raison = f"perte de la semaine {p['semaine_net'] / base_sem * 100:.2f} % ≤ {lim['perte_max_semaine_pct']} %"
    ventes = [o for o in vues.operations_enrichies(ops) if o["type"] == "VENTE"]
    serie = 0
    for o in reversed(ventes):
        if o["pnl_realise"] is not None and o["pnl_realise"] < 0:
            serie += 1
        else:
            break
    if not raison and serie >= lim["pertes_consecutives_max"]:
        raison = f"{serie} pertes consécutives (maximum {lim['pertes_consecutives_max']})"
    if raison and not lire_etat(moteur, SUSPENSION):
        ecrire_etat(moteur, SUSPENSION, True, raison, quand, "Shield")
    return raison


# --- contrôle d'une proposition ------------------------------------------------------
def controler(moteur: Engine, regles: dict, cal: Calendrier, pf: Portefeuille, prop: Proposition,
              quand: datetime, mode: str = "PAPER") -> Verdict:
    v = Verdict(ok=True)

    def ctrl(nom: str, ok: bool, detail: str):
        v.controles.append((nom, bool(ok), detail))

    aujourd_hui = cal.local(quand).date()
    actions = {a["ticker"]: a for a in regles.get("actions_surveillees") or []}
    positions = pf.positions()

    susp = systeme_suspendu(moteur)
    ctrl("Arrêt / suspension", susp is None, susp or "aucune suspension")

    ok_instr = prop.instrument == "action" and prop.bourse == "BVC"
    ctrl("Instrument", ok_instr, "action de la Bourse de Casablanca" if ok_instr
         else f"{prop.instrument} / {prop.bourse} interdit (uniquement des actions BVC)")
    ctrl("Sens", prop.sens in {"ACHAT", "VENTE"}, prop.sens)
    ok_q = isinstance(prop.quantite, int) and not isinstance(prop.quantite, bool) and prop.quantite >= 1
    ctrl("Quantité", ok_q, f"{prop.quantite}")
    ctrl("Prix limite", prop.prix_limite > 0, f"{prop.prix_limite}")

    # séance : ouverte, et c'est la séance en cours ou la suivante
    try:
        ouverte = cal.est_jour_de_seance(prop.seance_visee)
        prochaine = aujourd_hui if cal.est_jour_de_seance(aujourd_hui) and \
            cal.local(quand).strftime("%H:%M") < cal.horaires_du_jour(aujourd_hui)["cloture"] \
            else cal.seance_suivante(aujourd_hui)
        ok_s = ouverte and prop.seance_visee in {prochaine, aujourd_hui} and prop.seance_visee >= aujourd_hui
        ctrl("Séance", ok_s, f"{prop.seance_visee:%d/%m/%Y} " + ("ouverte" if ok_s else
             "fermée, passée ou trop lointaine (seulement la séance en cours ou la suivante)"))
    except CalendrierNonVerifie as e:
        ctrl("Séance", False, str(e))

    # donnée fraîche : dernier cours = dernière séance terminée
    dc = vues.dernier_cours(moteur, prop.ticker)
    try:
        derniere_seance = cal.dernieres_seances(prop.seance_visee - timedelta(days=1), 1)[0]
    except CalendrierNonVerifie:
        derniere_seance = None
    frais_ok = dc is not None and derniere_seance is not None and dc["seance"] >= derniere_seance
    ctrl("Donnée fraîche", frais_ok,
         f"dernier cours {dc['cloture']} {DEVISE} du {dc['seance']:%d/%m/%Y}" if dc else "aucun cours connu")
    if dc:
        ecart = abs(prop.prix_limite / dc["cloture"] - 1) * 100
        ctrl("Prix cohérent", ecart <= cal.seuil_variation_pct,
             f"limite à {ecart:.1f} % du dernier cours (max {cal.seuil_variation_pct} %)")

    # ventes : uniquement ce qu'on détient
    if prop.sens == "VENTE":
        det = positions.get(prop.ticker)
        ctrl("Vente de titres détenus", det is not None and ok_q and prop.quantite <= det.quantite,
             f"{prop.quantite} demandées, {det.quantite if det else 0} détenues")
    else:
        ctrl("Valeur autorisée", prop.ticker in actions, "dans ma liste" if prop.ticker in actions else "hors de ma liste")
        ctrl("Prix maximum", prop.prix_limite <= regles["filtres"]["prix_max_par_action_mad"],
             f"{prop.prix_limite} {DEVISE} (max {regles['filtres']['prix_max_par_action_mad']} {DEVISE})")
        strat = regles.get("strategie") or {}
        mode_tendance = strat.get("type") == "tendance" and not regles["risque"].get("stop_obligatoire", True)
        if mode_tendance:
            ctrl("Stop de tendance", True, f"vente si la clôture de fin de mois passe sous la moyenne "
                 f"{strat.get('moyenne_jours')} séances (stratégie {strat.get('active')}, accord écrit du 29/11/2026)")
        else:
            ctrl("Stop présent", prop.stop is not None and 0 < prop.stop < prop.prix_limite,
                 f"stop {prop.stop}" if prop.stop else "AUCUN STOP")
        if ok_q and (mode_tendance or (prop.stop and 0 < prop.stop < prop.prix_limite)):
            montant = prop.quantite * prop.prix_limite
            f_achat = frais_ordre(montant, regles["frais"])["total"]
            cours = {t: (vues.dernier_cours(moteur, t) or {}).get("cloture", p.prix_revient)
                     for t, p in positions.items()}
            capital = pf.cash_total() + sum(positions[t].quantite * c for t, c in cours.items())
            if mode_tendance:
                # risque affiché : ce que coûterait une baisse jusqu'à l'alerte (-15 %) puis une vente
                alerte = (strat.get("alertes") or {}).get("perte_par_action_pct", 15)
                v.risque_mad = round(montant * alerte / 100 + f_achat + frais_ordre(montant, regles["frais"])["total"], 2)
                v.risque_pct = round(v.risque_mad / capital * 100, 2)
                v.risque_gap_mad = None
            else:
                f_vente = frais_ordre(prop.quantite * prop.stop, regles["frais"])["total"]
                v.risque_mad = round(prop.quantite * (prop.prix_limite - prop.stop) + f_achat + f_vente, 2)
                v.risque_pct = round(v.risque_mad / capital * 100, 2)
                v.risque_gap_mad = round(prop.quantite * (prop.prix_limite - prop.stop * (1 - cal.seuil_variation_pct / 100))
                                         + f_achat + f_vente, 2)
                max_r = regles["risque"]["risque_par_trade_pct"]
                ctrl("Risque par trade", v.risque_pct <= max_r,
                     f"{v.risque_mad} {DEVISE} = {v.risque_pct} % du capital (max {max_r} %) ; "
                     f"si gap de {cal.seuil_variation_pct:g} % sous le stop : {v.risque_gap_mad} {DEVISE}")
            dispo = pf.cash_disponible(prop.seance_visee)
            ctrl("Cash disponible", montant + f_achat <= dispo,
                 f"besoin {montant + f_achat:.2f} {DEVISE}, disponible {dispo:.2f} {DEVISE} (ventes non réglées exclues)")
            expo = (positions[prop.ticker].quantite * cours[prop.ticker] if prop.ticker in positions else 0) + montant
            lim = regles["limites_shield"]
            ctrl("Exposition par valeur", expo / capital * 100 <= lim["exposition_max_par_valeur_pct"],
                 f"{expo / capital * 100:.1f} % (max {lim['exposition_max_par_valeur_pct']} %)")
            secteur = actions.get(prop.ticker, {}).get("secteur")
            expo_s = montant + sum(positions[t].quantite * cours[t] for t in positions
                                   if actions.get(t, {}).get("secteur") == secteur)
            ctrl("Exposition par secteur", expo_s / capital * 100 <= lim["exposition_max_par_secteur_pct"],
                 f"{secteur} : {expo_s / capital * 100:.1f} % (max {lim['exposition_max_par_secteur_pct']} %)")
            vol = _volume_moyen(moteur, prop.ticker, regles["filtres"]["volume_moyen_jours"])
            plafond = vol * regles["filtres"]["part_max_du_volume_moyen_pct"] / 100
            ctrl("Liquidité", montant <= plafond,
                 f"{montant:.0f} {DEVISE} pour un plafond de {plafond:.0f} {DEVISE} "
                 f"({regles['filtres']['part_max_du_volume_moyen_pct']} % du volume moyen)")
        if mode == "REEL":
            ok_lab = prop.regle in (regles.get("regles_validees_par_lab") or [])
            ctrl("Règle validée par Lab", ok_lab, "validée" if ok_lab else "NON validée : interdit en mode RÉEL")

    # doublon : même valeur, même sens, ticket encore ouvert
    with moteur.connect() as c:
        doublon = c.execute(select(tickets.c.id).where(
            tickets.c.ticker == prop.ticker, tickets.c.sens == prop.sens,
            tickets.c.statut == "A_SAISIR")).first()
    ctrl("Pas de doublon", doublon is None, "aucun ticket identique ouvert" if doublon is None
         else f"ticket #{doublon[0]} déjà ouvert pour {prop.ticker} ({prop.sens})")

    v.ok = all(ok for _, ok, _ in v.controles)
    journaliser(moteur, quand, NOM, "verdict" if v.ok else "blocage",
                f"{prop.sens} {prop.quantite} {prop.ticker} @ {prop.prix_limite} : "
                + ("AUTORISÉ" if v.ok else "BLOQUÉ — " + " ; ".join(v.raisons_blocage)),
                ticker=prop.ticker, details={"controles": v.controles})
    return v


def _volume_moyen(moteur: Engine, ticker: str, n: int) -> float:
    from ..db import barres
    with moteur.connect() as c:
        vols = [r[0] or 0 for r in c.execute(select(barres.c.volume_mad).where(barres.c.ticker == ticker)
                                              .order_by(barres.c.seance.desc()).limit(n))]
    return sum(vols) / n if vols else 0.0


def taille_position(regles: dict, capital: float, prix: float, stop: float) -> int:
    """Nombre d'actions pour risquer au plus X % du capital entre le prix et le stop."""
    risque = capital * regles["risque"]["risque_par_trade_pct"] / 100
    return max(0, math.floor(risque / (prix - stop)))

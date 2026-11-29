"""STRATÉGIE DE PORTEFEUILLE (S2 « Panier + tendance », choisie le 29/11/2026).

Chaque FIN DE MOIS (dernière séance du mois), après l'import des cours du jour :
  - on calcule les poids visés (lab_allocation._cibles : MM100, plafonds 20 %/40 %) ;
  - on propose les VENTES (actions passées sous leur MM100 = stop de tendance, ou en surpoids)
    puis les ACHATS, pour la séance suivante ;
  - chaque proposition passe par Shield puis par MON approbation (expiration 9h00).
Chaque jour : alertes (sans vente) si une action perd plus de 15 % depuis l'achat ou si le
portefeuille perd plus de 20 % depuis son plus haut.
Code déterministe, sans IA. Ne vend ni n'achète jamais seul.
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta

from sqlalchemy import select

from ..calendrier import CalendrierNonVerifie
from ..db import barres, journaliser
from ..marche import DEVISE
from .. import vues
from .lab_allocation import STRATEGIES, _cibles, params_depuis_regles
from .shield import Proposition
from .ticket import Contexte, _enregistrer_proposition

NOM = "strategie"


def est_fin_de_mois(cal, jour: date) -> bool:
    try:
        return cal.seance_suivante(jour).month != jour.month
    except CalendrierNonVerifie:
        j = jour + timedelta(days=1)
        while j.weekday() >= 5:
            j += timedelta(days=1)
        return j.month != jour.month


def _series(ctx: Contexte, seance: date, tickers: list[str], profondeur: int = 400):
    with ctx.moteur.connect() as c:
        rows = c.execute(select(barres.c.ticker, barres.c.seance, barres.c.cloture).where(
            barres.c.ticker.in_(tickers), barres.c.seance <= seance,
            barres.c.seance >= seance - timedelta(days=profondeur * 2))).all()
    dates = sorted({r.seance for r in rows})
    par = {(r.ticker, r.seance): r.cloture for r in rows}
    return dates, {t: [par.get((t, d)) for d in dates] for t in tickers}


def proposer_reequilibrage(ctx: Contexte, seance: date, quand: datetime) -> list[int]:
    r = ctx.regles
    strat = r["strategie"]
    tickers = [a["ticker"] for a in r.get("actions_surveillees") or []]
    secteurs = {a["ticker"]: a["secteur"] for a in r.get("actions_surveillees") or []}
    dates, closes = _series(ctx, seance, tickers)
    if not dates or dates[-1] != seance:
        journaliser(ctx.moteur, quand, NOM, "blocage", f"Rééquilibrage impossible : pas de cours du {seance:%d/%m/%Y}.")
        return []
    i = len(dates) - 1
    p = params_depuis_regles(r, strat["active"], ctx.cal.delai_reglement)
    cibles = _cibles(STRATEGIES[strat["active"]], tickers, closes, i, secteurs, p)
    pos = ctx.pf.positions()
    cours = {t: closes[t][i] for t in tickers if closes[t][i] is not None}
    sans_cours = [t for t in pos if t not in cours]
    if sans_cours:
        journaliser(ctx.moteur, quand, NOM, "info", f"Pas d'échange aujourd'hui pour {', '.join(sans_cours)} : "
                    "positions conservées telles quelles ce mois-ci (aucun ordre sans cours du jour).")
    valeur = ctx.pf.cash_total() + sum(pp.quantite * (cours.get(t) or (vues.dernier_cours(ctx.moteur, t) or {}).get(
        "cloture", pp.prix_revient)) for t, pp in pos.items())
    try:
        visee = ctx.cal.seance_suivante(seance)
    except CalendrierNonVerifie as e:
        journaliser(ctx.moteur, quand, NOM, "blocage", f"Rééquilibrage impossible : {e}")
        return []
    n = strat["moyenne_jours"]
    dec = ctx.cal.decimales_prix
    ventes, achats = [], []
    for t in tickers:
        if t not in cours:
            continue
        c = cours[t]
        fen = [x for x in closes[t] if x is not None][-n:]
        mm = sum(fen) / len(fen) if len(fen) == n else None
        actuel = pos[t].quantite * c if t in pos else 0.0
        w = cibles.get(t, 0.0)
        ecart = w * valeur - actuel
        if abs(ecart) < valeur * strat.get("ordre_min_pct", 2.0) / 100:
            continue
        etat = (f"clôture {c:g} {DEVISE} {'>' if mm and c > mm else '≤'} moyenne {n} séances "
                f"{mm:.0f} {DEVISE}" if mm else f"moins de {n} séances d'historique")
        if ecart < 0 and t in pos:
            q = pos[t].quantite if w == 0 else min(pos[t].quantite, math.ceil(-ecart / c))
            motif = "STOP DE TENDANCE : vendre" if w == 0 else f"surpoids : ramener à {w * 100:.0f} %"
            ventes.append((Proposition(t, "VENTE", q, round(c * 0.99, dec), None, visee, f"{strat['active']} — fin de mois"),
                           f"{t} : {etat} → {motif}."))
        elif ecart > 0:
            limite = round(c * (1 + r["tickets"]["marge_prix_limite_pct"] / 100), dec)
            q = math.floor(ecart / limite)
            if q >= 1:
                achats.append((Proposition(t, "ACHAT", q, limite, None, visee, f"{strat['active']} — fin de mois"),
                               f"{t} : {etat} → à détenir, poids visé {w * 100:.0f} % du portefeuille."))
    ids = [_enregistrer_proposition(ctx, prop, None, raison, quand) for prop, raison in ventes + achats]
    journaliser(ctx.moteur, quand, NOM, "reequilibrage",
                f"Rééquilibrage de fin de mois ({seance:%d/%m/%Y}) : {len(ventes)} vente(s), {len(achats)} achat(s) "
                f"proposés pour le {visee:%d/%m/%Y}. Valeur du portefeuille {valeur:,.0f} {DEVISE}.".replace(",", " "))
    return ids


def alertes_risque(ctx: Contexte, quand: datetime) -> list[str]:
    al = (ctx.regles.get("strategie") or {}).get("alertes") or {}
    res = []
    for t, pp in ctx.pf.positions().items():
        dc = vues.dernier_cours(ctx.moteur, t)
        if dc and pp.prix_revient and (dc["cloture"] / pp.prix_revient - 1) * 100 <= -al.get("perte_par_action_pct", 15):
            res.append(f"{ctx.nom(t)} ({t}) : {(dc['cloture'] / pp.prix_revient - 1) * 100:.1f} % depuis l'achat "
                       f"(cours {dc['cloture']:g} {DEVISE}, prix de revient {pp.prix_revient:.0f} {DEVISE}). "
                       "Pas de vente automatique : la stratégie vendra en fin de mois si la tendance est cassée.")
    courbe = vues.courbe_valeur(ctx.moteur, ctx.pf.operations(), ctx.cal, ctx.cal.local(quand).date())
    dd = vues.drawdown([x.valeur for x in courbe])
    if dd["actuel_pct"] >= al.get("baisse_portefeuille_pct", 20):
        res.append(f"Le portefeuille est à -{dd['actuel_pct']:.1f} % de son plus haut. Rappel : c'est le moment où l'on "
                   "est tenté de tout vendre ; la stratégie, elle, ne décide qu'en fin de mois.")
    for a in res:
        journaliser(ctx.moteur, quand, NOM, "alerte", a)
    return res

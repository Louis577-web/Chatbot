"""LAB — stratégies de PORTEFEUILLE à faible rotation (BRVM, données « clôtures seulement »).

Paramètres FIXÉS LE 29/11/2026, AVANT d'avoir vu les résultats (pas d'ajustement après coup) :
  S1 « Panier conservé »       : parts égales, rééquilibrage tous les 12 mois.
  S2 « Panier + tendance »     : fin de mois, on garde une action si clôture > moyenne 100 séances.
  S3 « Momentum mensuel »      : fin de mois, les 4 meilleures sur 126 séances (si > 0), parts égales.
Communs : plafonds 20 %/valeur et 40 %/secteur ; pas d'ordre < 2 % du portefeuille ;
exécution à la clôture de la séance suivante ± slippage ; frais d'ordre, frais fixes du compte,
impôt sur chaque vente gagnante, règlement J+delai. Code déterministe, sans IA.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

from ..data.bvc import Barre
from ..frais import frais_ordre

STRATEGIES = {
    "S1_panier_conserve": {"type": "panier", "reequilibrage_mois": 12},
    "S2_panier_tendance": {"type": "tendance", "mm": 100},
    "S3_momentum": {"type": "momentum", "fenetre": 126, "nombre": 4},
}
ORDRE_MIN_PCT = 2.0


@dataclass
class ParamsAlloc:
    strategie: str
    capital: float
    frais_cfg: dict
    slippage_pct: float
    taux_impot_pct: float
    delai_reglement: int
    frais_fixes_an: float
    conservation_pct_trimestre: float
    expo_valeur_pct: float
    expo_secteur_pct: float


@dataclass
class ResultatAlloc:
    courbe: list[tuple[date, float]]
    nb_ordres: int = 0
    frais_ordres: float = 0.0
    frais_compte: float = 0.0
    impots: float = 0.0
    ordres_impossibles: int = 0
    journal: list[str] = field(default_factory=list)

    def metriques(self, capital: float) -> dict:
        vals = [v for _, v in self.courbe]
        sommet, dd = vals[0], 0.0
        for v in vals:
            sommet = max(sommet, v)
            dd = max(dd, (sommet - v) / sommet * 100)
        ans = max((self.courbe[-1][0] - self.courbe[0][0]).days / 365.25, 1e-9)
        return {"rendement_net_pct": round((vals[-1] / capital - 1) * 100, 2),
                "rendement_annualise_pct": round(((vals[-1] / capital) ** (1 / ans) - 1) * 100, 2),
                "drawdown_max_pct": round(dd, 2), "nb_ordres": self.nb_ordres,
                "frais_ordres": round(self.frais_ordres, 2), "frais_compte": round(self.frais_compte, 2),
                "impots": round(self.impots, 2), "ordres_impossibles": self.ordres_impossibles,
                "valeur_finale": round(vals[-1], 2)}


def _cibles(strat: dict, tickers: list[str], closes: dict, i: int, secteurs: dict, p: ParamsAlloc) -> dict[str, float]:
    """Poids visés (0..1) à la décision de l'indice i. Les actions sans cours connu sont ignorées."""
    dispo = [t for t in tickers if closes[t][i] is not None]
    if strat["type"] == "panier":
        choix = dispo
    elif strat["type"] == "tendance":
        n = strat["mm"]
        choix = []
        for t in dispo:
            fen = [c for c in closes[t][max(0, i - n * 2):i + 1] if c is not None][-n:]
            if len(fen) == n and closes[t][i] > sum(fen) / n:
                choix.append(t)
    else:
        n, k = strat["fenetre"], strat["nombre"]
        perfs = []
        for t in dispo:
            passe = [c for c in closes[t][max(0, i - n * 2):i - n + 1] if c is not None]
            if len([c for c in closes[t][:i + 1] if c is not None]) > n and passe:
                perf = closes[t][i] / passe[-1] - 1
                if perf > 0:
                    perfs.append((perf, t))
        choix = [t for _, t in sorted(perfs, reverse=True)[:k]]
    if not choix:
        return {}
    w = min(1 / len(choix), p.expo_valeur_pct / 100)
    poids = {t: w for t in choix}
    for s in {secteurs.get(t) for t in choix}:                       # plafond par secteur
        membres = [t for t in choix if secteurs.get(t) == s]
        total = sum(poids[t] for t in membres)
        if total > p.expo_secteur_pct / 100:
            for t in membres:
                poids[t] *= (p.expo_secteur_pct / 100) / total
    return poids


def simuler_allocation(barres: dict[str, list[Barre]], secteurs: dict[str, str], p: ParamsAlloc,
                       debut: date, fin: date) -> ResultatAlloc:
    strat = STRATEGIES[p.strategie]
    seances = sorted({b.seance for bs in barres.values() for b in bs if b.seance <= fin})
    pj = {t: {b.seance: b for b in bs} for t, bs in barres.items()}
    closes = {t: [(pj[t][d].cloture if d in pj[t] else None) for d in seances] for t in barres}
    tickers = sorted(barres)
    i0 = next(i for i, d in enumerate(seances) if d >= debut)
    cash, a_regler = p.capital, []
    qte = {t: 0 for t in tickers}
    cout = {t: 0.0 for t in tickers}
    dernier = {}
    res = ResultatAlloc([])
    ordres: list[tuple[str, float]] = []        # (ticker, poids visé) à exécuter à la prochaine séance
    tva = 1 + p.frais_cfg.get("tva_pct", 0) / 100
    derniere_decision = None

    def frais(m):
        return frais_ordre(m, p.frais_cfg, 0)["total"]

    for i in range(i0, len(seances)):
        d = seances[i]
        cash += sum(a for j, a in a_regler if j <= i)
        a_regler = [(j, a) for j, a in a_regler if j > i]
        for t in tickers:
            if closes[t][i] is not None:
                dernier[t] = closes[t][i]
        valeur = cash + sum(a for _, a in a_regler) + sum(qte[t] * dernier.get(t, 0) for t in tickers)

        # 1) exécution des ordres décidés la veille : ventes d'abord, puis achats avec le cash réglé
        if ordres:
            cibles = dict(ordres)
            ordres = []
            ventes, achats = [], []
            for t in tickers:
                b = pj[t].get(d)
                if b is None or b.cloture is None or b.volume_mad <= 0:
                    if abs(cibles.get(t, 0) * valeur - qte[t] * dernier.get(t, 0)) > valeur * ORDRE_MIN_PCT / 100:
                        res.ordres_impossibles += 1
                    continue
                ecart = cibles.get(t, 0) * valeur - qte[t] * b.cloture
                if abs(ecart) < valeur * ORDRE_MIN_PCT / 100:
                    continue
                (ventes if ecart < 0 else achats).append((t, ecart, b.cloture))
            for t, ecart, c in ventes:
                prix = c * (1 - p.slippage_pct / 100)
                q = min(qte[t], math.ceil(-ecart / c)) if cibles.get(t, 0) > 0 else qte[t]
                if q <= 0:
                    continue
                brut = q * prix
                f = frais(brut)
                pv = brut - f - cout[t] * q / qte[t]
                imp = max(0.0, pv) * p.taux_impot_pct / 100
                cout[t] -= cout[t] * q / qte[t]
                qte[t] -= q
                a_regler.append((i + p.delai_reglement, brut - f - imp))
                res.nb_ordres += 1
                res.frais_ordres += f
                res.impots += imp
            for t, ecart, c in achats:
                prix = c * (1 + p.slippage_pct / 100)
                q = math.floor(ecart / prix)
                while q >= 1 and q * prix + frais(q * prix) > cash:
                    q -= 1
                if q < 1:
                    res.ordres_impossibles += 1
                    continue
                m = q * prix
                f = frais(m)
                cash -= m + f
                qte[t] += q
                cout[t] += m + f
                res.nb_ordres += 1
                res.frais_ordres += f

        # 2) frais fixes du compte
        titres = sum(qte[t] * dernier.get(t, 0) for t in tickers)
        fj = (p.frais_fixes_an / 252 + titres * p.conservation_pct_trimestre / 100 / 63) * tva
        cash -= fj
        res.frais_compte += fj

        # 3) décision : dernière séance du mois (S2, S3) ; début puis tous les N mois (S1)
        fin_de_mois = i + 1 < len(seances) and seances[i + 1].month != d.month
        if strat["type"] == "panier":
            decide = derniere_decision is None or (
                fin_de_mois and (d.year - derniere_decision.year) * 12 + d.month - derniere_decision.month
                >= strat["reequilibrage_mois"])
        else:
            decide = fin_de_mois or derniere_decision is None
        if decide and i + 1 < len(seances):
            derniere_decision = d
            ordres = list(_cibles(strat, tickers, closes, i, secteurs, p).items())
            ordres += [(t, 0.0) for t in tickers if t not in dict(ordres) and qte[t] > 0]

        valeur = cash + sum(a for _, a in a_regler) + sum(qte[t] * dernier.get(t, 0) for t in tickers)
        res.courbe.append((d, round(valeur, 2)))
    return res


def params_depuis_regles(regles: dict, strategie: str, delai: int, courtage_pct: float | None = None) -> ParamsAlloc:
    f = dict(regles["frais"], **({"courtage_pct_ht": courtage_pct} if courtage_pct is not None else {}))
    return ParamsAlloc(strategie, regles["capital"]["depart_mad"], f, regles.get("lab", {}).get("slippage_pct", 1.0),
                       regles["fiscalite"]["plus_values_actions_cotees_pct"], delai,
                       f.get("tenue_compte_an_ht", 0) or 0, f.get("conservation_pct_trimestre_ht", 0) or 0,
                       regles["limites_shield"]["exposition_max_par_valeur_pct"],
                       regles["limites_shield"]["exposition_max_par_secteur_pct"])

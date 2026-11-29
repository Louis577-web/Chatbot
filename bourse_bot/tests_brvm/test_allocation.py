"""Tests du moteur de stratégies de portefeuille (données FICTIVES)."""
from datetime import date, timedelta

import pytest

from app.agents.lab_allocation import ParamsAlloc, simuler_allocation, _cibles
from app.data.bvc import Barre

FRAIS = {"courtage_pct_ht": 0.2, "commission_bourse_pct_ht": 0.3, "reglement_livraison_pct_ht": 0.1, "tva_pct": 18}


def p(strat, **k):
    base = dict(strategie=strat, capital=200000, frais_cfg=FRAIS, slippage_pct=1.0, taux_impot_pct=5,
                delai_reglement=2, frais_fixes_an=0, conservation_pct_trimestre=0,
                expo_valeur_pct=20, expo_secteur_pct=40)
    base.update(k)
    return ParamsAlloc(**base)


def jours(n, debut=date(2024, 1, 1)):
    res, d = [], debut
    while len(res) < n:
        if d.weekday() < 5:
            res.append(d)
        d += timedelta(days=1)
    return res


def serie(t, prix):
    return [Barre(t, d, None, None, None, c, 1e8, 1000, 0) for d, c in zip(jours(len(prix)), prix)]


def test_panier_marche_plat_perd_seulement_les_frais():
    bs = {t: serie(t, [1000.0] * 300) for t in "ABCDEF"}
    r = simuler_allocation(bs, {t: t for t in bs}, p("S1_panier_conserve"), jours(300)[0], jours(300)[-1])
    m = r.metriques(200000)
    assert -3 < m["rendement_net_pct"] < 0 and m["nb_ordres"] == 6        # 6 achats, rien d'autre


def test_panier_marche_haussier_gagne():
    bs = {t: serie(t, [1000.0 * (1.001 ** i) for i in range(300)]) for t in "ABCDEF"}
    r = simuler_allocation(bs, {t: t for t in bs}, p("S1_panier_conserve"), jours(300)[0], jours(300)[-1])
    assert r.metriques(200000)["rendement_net_pct"] > 15


def test_pas_de_regard_vers_le_futur_achat_le_lendemain():
    prix = [1000.0] + [2000.0] * 299               # le prix double dès le 2e jour
    bs = {t: serie(t, prix) for t in "ABCDEF"}
    r = simuler_allocation(bs, {t: t for t in bs}, p("S1_panier_conserve"), jours(300)[0], jours(300)[-1])
    assert r.metriques(200000)["rendement_net_pct"] < 0     # acheté à 2000 (lendemain), pas à 1000


def test_plafonds_valeur_et_secteur():
    closes = {t: [1000.0] for t in "ABCD"}
    poids = _cibles({"type": "panier"}, list("ABCD"), closes, 0, {"A": "Banques", "B": "Banques", "C": "Banques", "D": "X"},
                    p("S1_panier_conserve"))
    assert all(w <= 0.20 + 1e-9 for w in poids.values())
    assert sum(poids[t] for t in "ABC") <= 0.40 + 1e-9


def test_tendance_sort_en_baisse():
    prix = [1000.0 * (1.002 ** i) for i in range(150)] + [1300.0 * (0.995 ** i) for i in range(150)]
    bs = {t: serie(t, prix) for t in "ABCDEF"}
    r1 = simuler_allocation(bs, {t: t for t in bs}, p("S1_panier_conserve"), jours(300)[0], jours(300)[-1])
    r2 = simuler_allocation(bs, {t: t for t in bs}, p("S2_panier_tendance"), jours(300)[0], jours(300)[-1])
    assert r2.metriques(200000)["drawdown_max_pct"] < r1.metriques(200000)["drawdown_max_pct"]

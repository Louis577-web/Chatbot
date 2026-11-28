"""Tests de Lab sur des séries FICTIVES construites pour piéger le simulateur."""
from datetime import date, timedelta

import pytest

from app.agents.lab import Params, alertes, decouper_periodes, simuler
from app.data.bvc import Barre

FRAIS = {"courtage_pct_ht": 0.6, "commission_bourse_pct_ht": 0.1, "reglement_livraison_pct_ht": 0.2,
         "tva_pct": 10, "verifie": False}


def params(**k):
    base = dict(n_mm=20, jeu="test", objectif_pct=10.0, stop_pct=7.0, duree_max_jours=35, sortie_sous_mm=False,
                min_courtage=0, capital=2000, risque_pct=1.0, expo_valeur_pct=100, expo_secteur_pct=100,
                part_adv_pct=100, prix_max=300, slippage_pct=0.0, taux_impot_pct=15, frais_cfg=FRAIS)
    base.update(k)
    return Params(**base)


def jours(n, debut=date(2025, 1, 6)):
    res, d = [], debut
    while len(res) < n:
        if d.weekday() < 5:
            res.append(d)
        d += timedelta(days=1)
    return res


def serie(ohlc, ticker="AAA", vol=1e7):
    return [Barre(ticker, d, o, h, l, c, vol, 1000, 10) for d, (o, h, l, c) in zip(jours(len(ohlc)), ohlc)]


def plat_puis_signal():
    """21 jours à 10 puis 9 (sous la moyenne), puis 12 (croisement)."""
    return [(10, 10, 10, 10)] * 20 + [(9, 9, 9, 9), (12, 12, 12, 12)]


def test_achat_a_l_ouverture_du_lendemain_pas_au_cours_du_signal():
    ohlc = plat_puis_signal() + [(13, 13, 13, 13), (5, 5, 5, 5)]        # J+1 ouvre à 13, puis chute
    r = simuler({"AAA": serie(ohlc)}, {"AAA": "X"}, params(), date(2025, 1, 6), date(2025, 12, 31))
    assert r.trades[0].prix_entree == 13          # jamais 12 (clôture du signal) : pas de triche


def test_gap_sous_le_stop_vend_a_l_ouverture_perte_superieure_au_stop():
    ohlc = plat_puis_signal() + [(12, 12, 12, 12), (9, 9, 8.5, 9)]          # entrée 12, stop 11.16, ouverture 9
    r = simuler({"AAA": serie(ohlc)}, {"AAA": "X"}, params(), date(2025, 1, 6), date(2025, 12, 31))
    tr = r.trades[0]
    assert tr.prix_sortie == 9 and "GAP" in tr.motif
    assert (tr.prix_sortie / tr.prix_entree - 1) * 100 < -7                  # la perte dépasse le stop prévu


def test_stop_et_objectif_le_meme_jour_on_suppose_le_stop():
    ohlc = plat_puis_signal() + [(12, 12, 12, 12), (12, 14, 11, 12)]        # cible 13.2 ET stop 11.16 touchés
    r = simuler({"AAA": serie(ohlc)}, {"AAA": "X"}, params(), date(2025, 1, 6), date(2025, 12, 31))
    assert r.trades[0].motif == "stop touché"


def test_objectif_atteint_et_impot_15_pct_sur_le_gain():
    ohlc = plat_puis_signal() + [(12, 12, 12, 12), (12, 13.5, 12, 13.4)]
    r = simuler({"AAA": serie(ohlc)}, {"AAA": "X"}, params(), date(2025, 1, 6), date(2025, 12, 31))
    tr = r.trades[0]
    assert tr.motif == "objectif atteint" and tr.prix_sortie == pytest.approx(13.2)
    plus_value = tr.quantite * tr.prix_sortie - tr.frais_vente - tr.cout
    assert tr.impot == pytest.approx(plus_value * 0.15, abs=0.01) and tr.impot > 0


def test_perte_sans_impot():
    ohlc = plat_puis_signal() + [(12, 12, 12, 12), (11.5, 11.5, 11, 11)]
    tr = simuler({"AAA": serie(ohlc)}, {"AAA": "X"}, params(), date(2025, 1, 6), date(2025, 12, 31)).trades[0]
    assert tr.impot == 0 and tr.pnl_net < 0


def test_jour_sans_cours_aucune_vente_possible():
    ohlc = plat_puis_signal() + [(12, 12, 12, 12)]
    barres = serie(ohlc)
    d_trou = jours(len(ohlc) + 1)[-1]
    barres.append(Barre("AAA", d_trou, None, None, None, None, 5e6, 0, 0))   # trou réel de la source
    r = simuler({"AAA": barres}, {"AAA": "X"}, params(), date(2025, 1, 6), date(2025, 12, 31))
    assert r.trades == [] and r.ouverts == 1


def test_taille_limitee_par_le_risque_de_1_pct():
    ohlc = plat_puis_signal() + [(12, 12, 12, 12)] * 2
    r = simuler({"AAA": serie(ohlc)}, {"AAA": "X"}, params(), date(2025, 1, 6), date(2025, 12, 31))
    # 1 % de 2000 = 20 MAD de risque ; stop 7 % de 12 = 0,84 MAD/action -> 23 actions max
    assert r.ouverts == 1
    assert r.courbe[-1][1] < 2000                     # frais payés


def test_cash_d_une_vente_indisponible_avant_j3():
    # A est vendu au stop, B donne un signal le lendemain : sans le cash de A (J+3), B est refusé
    a = plat_puis_signal() + [(12, 12, 12, 12), (11, 11, 11, 11)] + [(11, 11, 11, 11)] * 5
    b = [(10, 10, 10, 10)] * 21 + [(10, 10, 10, 10), (10, 10, 10, 10), (9, 9, 9, 9), (12, 12, 12, 12)] + [(12, 12, 12, 12)] * 3
    p = params(risque_pct=50, stop_pct=7.0)           # taille énorme pour consommer tout le cash
    r = simuler({"AAA": serie(a, "AAA"), "BBB": serie(b, "BBB")}, {"AAA": "X", "BBB": "Y"}, p,
                date(2025, 1, 6), date(2025, 12, 31))
    assert r.refus.get("taille < 1 action (cash, risque, exposition ou liquidité)", 0) >= 1


def test_alertes_trop_peu_de_trades_trop_beau_et_masi():
    m = {"nb_trades": 5, "profit_factor": 4.0, "taux_reussite_pct": 80, "rendement_annualise_pct": 60,
         "rendement_net_pct": 20}
    a = " ".join(alertes(m, m, 25.0))
    assert "NON significatif" in a and "TROP BEAU" in a and "PAS mieux que le simple achat du MASI" in a


def test_decoupage_entrainement_verification_sans_chevauchement():
    s = jours(300)
    (a, b), (c, d) = decouper_periodes(s)
    assert a < b < c < d and a == s[60] and d == s[-1]

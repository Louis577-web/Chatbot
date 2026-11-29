"""Stratégie S2 en production (PAPER) — données FICTIVES."""
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import insert, select

from app.agents.strategie import alertes_risque, est_fin_de_mois, proposer_reequilibrage
from app.agents.ticket import Contexte
from app.db import barres, propositions
from app.portefeuille import Portefeuille

FIN_MOIS = date(2026, 11, 30)                                  # lundi, dernière séance de novembre
SOIR = datetime(2026, 11, 30, 16, 0, tzinfo=timezone.utc)


def remplir(moteur, cal, tickers_hausse, tickers_baisse, fin=FIN_MOIS, n=130):
    seances, d = [], fin
    while len(seances) < n:
        if d.weekday() < 5 and (not cal.annee_verifiee(d.year) or cal.est_jour_de_seance(d)):
            seances.append(d)
        d -= timedelta(days=1)
    seances.reverse()
    lignes = []
    for i, d in enumerate(seances):
        for t in tickers_hausse:
            lignes.append((t, d, round(1000 * 1.003 ** i)))
        for t in tickers_baisse:
            lignes.append((t, d, round(2000 * 0.997 ** i)))
    with moteur.begin() as c:
        c.execute(insert(barres), [dict(ticker=t, seance=d, ouverture=None, plus_haut=None, plus_bas=None, cloture=x,
                                        volume_mad=5e7, quantite=10000, nb_transactions=0, source="test",
                                        recupere_le_utc="x") for t, d, x in lignes])


@pytest.fixture
def ctx(moteur, cal, regles_s2):
    pf = Portefeuille(moteur, cal, "PAPER")
    pf.deposer(200000, datetime(2026, 6, 1, 10, tzinfo=timezone.utc), "Capital", "test")
    return Contexte(moteur, regles_s2, cal, pf, "PAPER")


def props(ctx):
    with ctx.moteur.connect() as c:
        return [dict(x) for x in c.execute(select(propositions).order_by(propositions.c.id)).mappings()]


def test_fin_de_mois(cal):
    assert est_fin_de_mois(cal, FIN_MOIS) and not est_fin_de_mois(cal, date(2026, 11, 27))


def test_achete_seulement_les_actions_en_tendance(ctx, cal):
    remplir(ctx.moteur, cal, ["AAAA", "BBBB", "CCCC"], ["DDDD", "EEEE", "FFFF"])
    proposer_reequilibrage(ctx, FIN_MOIS, SOIR)
    ps = props(ctx)
    assert {p["ticker"] for p in ps} == {"AAAA", "BBBB", "CCCC"} and all(p["sens"] == "ACHAT" for p in ps)
    assert all(p["stop"] is None and p["statut"] == "EN_ATTENTE" for p in ps)          # Shield : stop de tendance accepté
    assert all(p["seance_visee"] == date(2026, 12, 1) for p in ps)
    assert all(p["quantite"] * p["prix_limite"] <= 200000 * 0.20 * 1.02 for p in ps)    # plafond 20 % par valeur


def test_stop_de_tendance_propose_la_vente(ctx, cal):
    remplir(ctx.moteur, cal, ["AAAA"], ["DDDD"])
    ctx.pf.acheter("DDDD", 10, 1500, 50, datetime(2026, 7, 1, 10, tzinfo=timezone.utc), "test", "test")
    proposer_reequilibrage(ctx, FIN_MOIS, SOIR)
    ventes = [p for p in props(ctx) if p["sens"] == "VENTE"]
    assert ventes and ventes[0]["ticker"] == "DDDD" and ventes[0]["quantite"] == 10
    assert "STOP DE TENDANCE" in ventes[0]["raison"]


def test_relance_le_meme_soir_sans_doublon(ctx, cal):
    remplir(ctx.moteur, cal, ["AAAA", "BBBB"], [])
    proposer_reequilibrage(ctx, FIN_MOIS, SOIR)
    n = len(props(ctx))
    proposer_reequilibrage(ctx, FIN_MOIS, SOIR)
    assert len(props(ctx)) == n


def test_pas_de_cours_du_jour_pas_de_reequilibrage(ctx, cal):
    remplir(ctx.moteur, cal, ["AAAA"], [], fin=date(2026, 11, 27))
    assert proposer_reequilibrage(ctx, FIN_MOIS, SOIR) == []


def test_alertes_15_pct_et_20_pct_sans_vente(ctx, cal):
    remplir(ctx.moteur, cal, [], ["DDDD"])
    ctx.pf.acheter("DDDD", 60, 2000, 50, datetime(2026, 6, 2, 10, tzinfo=timezone.utc), "test", "test")
    al = alertes_risque(ctx, SOIR)
    assert any("depuis l'achat" in a for a in al)
    assert ctx.pf.positions()["DDDD"].quantite == 60                                  # aucune vente automatique

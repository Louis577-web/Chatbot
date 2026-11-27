from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from app.frais import frais_ordre
from app.mode import MENTION_PAPER, mode_courant, mode_reel_actif
from app.portefeuille import OperationRefusee, Portefeuille
from tests.conftest import horloge

SRC = "test"


@pytest.fixture
def pf(moteur, cal):
    p = Portefeuille(moteur, cal, "PAPER")
    p.deposer(2000, horloge(date(2026, 11, 16), "10:00")(), "Capital de départ", SRC)
    return p


def t(jour, hhmm="11:00"):
    return horloge(jour, hhmm)()


def test_depot_initial(pf):
    assert pf.cash_total() == 2000 and pf.positions() == {}


def test_achat_dans_le_cash(pf):
    pf.acheter("IAM", 3, 89.0, 4.0, t(date(2026, 11, 16)), "test", SRC)
    assert pf.cash_total() == 2000 - 271
    p = pf.positions()["IAM"]
    assert p.quantite == 3 and p.prix_revient == pytest.approx(271 / 3)   # frais inclus


def test_achat_au_dela_du_cash_refuse(pf):
    with pytest.raises(OperationRefusee, match="cash disponible"):
        pf.acheter("BCP", 9, 249.0, 5.0, t(date(2026, 11, 16)), "test", SRC)


def test_vente_d_actions_non_detenues_refusee(pf):
    with pytest.raises(OperationRefusee, match="découvert"):
        pf.vendre("IAM", 1, 89.0, 1.0, 0, t(date(2026, 11, 16)), "test", SRC)


def test_vente_de_plus_que_detenu_refusee(pf):
    pf.acheter("IAM", 3, 89.0, 4.0, t(date(2026, 11, 16)), "test", SRC)
    with pytest.raises(OperationRefusee, match="3 détenues"):
        pf.vendre("IAM", 4, 89.0, 1.0, 0, t(date(2026, 11, 17)), "test", SRC)


def test_cash_d_une_vente_bloque_jusqu_au_reglement_j3(pf):
    pf.acheter("IAM", 20, 89.0, 10.0, t(date(2026, 11, 16)), "test", SRC)      # reste 210
    pf.vendre("IAM", 20, 95.0, 10.0, 0, t(date(2026, 11, 16), "14:00"), "test", SRC)  # +1890, réglé le 20/11
    assert pf.cash_total() == 2100
    assert pf.cash_disponible(date(2026, 11, 19)) == 210
    with pytest.raises(OperationRefusee):
        pf.acheter("IAM", 10, 89.0, 5.0, t(date(2026, 11, 19)), "cash pas encore réglé", SRC)
    assert pf.cash_disponible(date(2026, 11, 20)) == 2100


@pytest.mark.parametrize("instrument,bourse", [("future", "BVC"), ("opcvm", "BVC"), ("obligation", "BVC"),
                                               ("droit", "BVC"), ("action", "BRVM")])
def test_seules_les_actions_bvc_sont_autorisees(pf, instrument, bourse):
    with pytest.raises(OperationRefusee):
        pf.acheter("XXX", 1, 10.0, 0.0, t(date(2026, 11, 16)), "test", SRC, instrument=instrument, bourse=bourse)


@pytest.mark.parametrize("quantite,prix", [(0, 89.0), (-3, 89.0), (2.5, 89.0), (3, 0.0), (3, -1.0)])
def test_quantite_ou_prix_aberrant_refuse(pf, quantite, prix):
    with pytest.raises(OperationRefusee):
        pf.acheter("IAM", quantite, prix, 1.0, t(date(2026, 11, 16)), "test", SRC)


def test_operation_sans_raison_refusee(pf):
    with pytest.raises(OperationRefusee):
        pf.acheter("IAM", 1, 89.0, 1.0, t(date(2026, 11, 16)), "", SRC)


def test_historique_des_operations_ni_modifiable_ni_supprimable(pf, moteur):
    with pytest.raises(DatabaseError):
        with moteur.begin() as c:
            c.execute(text("UPDATE operations SET montant = 999999"))
    with pytest.raises(DatabaseError):
        with moteur.begin() as c:
            c.execute(text("DELETE FROM operations"))
    assert pf.cash_total() == 2000


def test_solde_total_cash_plus_actions(pf):
    pf.acheter("IAM", 3, 89.0, 4.0, t(date(2026, 11, 16)), "test", SRC)
    assert pf.valeur_totale({"IAM": 90.0}) == 1729 + 270
    with pytest.raises(KeyError):
        pf.valeur_totale({})                     # pas de cours connu : on ne devine pas


def test_frais_estimes_et_minimum(regles):
    f = frais_ordre(286, regles["frais"])
    assert f["estimation"] is True
    assert f["total"] == pytest.approx(286 * 0.009 * 1.1, abs=0.01)
    f20 = frais_ordre(286, regles["frais"], minimum_courtage_ht=20)
    assert f20["courtage_ht"] == 20 and f20["total"] > 20


# --- double verrou du mode RÉEL -----------------------------------------
@pytest.mark.parametrize("env,phrase,attendu", [
    (None, None, False), ("false", "go live", False), ("true", None, False),
    ("true", "GO LIVE", False), ("true", " go live", False), ("true", "golive", False),
    ("1", "go live", False), ("true", "go live", True), ("TRUE", "go live", True),
])
def test_double_verrou_mode_reel(env, phrase, attendu):
    assert mode_reel_actif(env, phrase) is attendu
    assert mode_courant(env, phrase) == ("REEL" if attendu else "PAPER")
    assert MENTION_PAPER == "PAPER – NE PAS SAISIR"

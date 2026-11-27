from datetime import date

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DatabaseError

from app.agents.scout import Scout
from app.data.bvc import FormatInattendu, SourceIndisponible
from app.db import battements, executions, journal, signaux
from tests.conftest import JOUR, FauxClient, horloge, serie_croisement


def lancer(moteur, regles, cal, client, jour=JOUR, hhmm="16:30"):
    return Scout(moteur, regles, cal, client, horloge=horloge(jour, hhmm)).executer()


def etat_battement(moteur):
    with moteur.connect() as c:
        return c.execute(select(battements.c.etat).where(battements.c.agent == "scout")).scalar_one()


def nb_signaux(moteur):
    with moteur.connect() as c:
        return len(c.execute(select(signaux)).all())


# --- cas normal ----------------------------------------------------------
def test_signal_produit_avec_regle_cours_heure_source(moteur, regles, cal):
    r = lancer(moteur, regles, cal, FauxClient(cal))
    assert r.statut == "termine"
    assert {s["regle"] for s in r.signaux} == {
        "Clôture au-dessus de la moyenne mobile 20 jours", "Clôture au-dessus de la moyenne mobile 50 jours"}
    s = r.signaux[0]
    assert s["statut"] == "actif" and s["ticker"] == "AAA"
    assert s["seance_visee"] == date(2026, 11, 30)                  # lundi, jamais le week-end
    assert "Bourse de Casablanca" in s["source"] and "différés" in s["source"]
    assert s["cree_le_utc"].endswith("+00:00")                      # stocké en UTC
    assert etat_battement(moteur) == "vert"


def test_pas_de_signal_sans_croisement(moteur, regles, cal):
    r = lancer(moteur, regles, cal, FauxClient(cal, closes=[100 + i for i in range(70)]))
    assert r.signaux == []


def test_relance_le_meme_jour_ne_cree_pas_de_doublon(moteur, regles, cal):
    lancer(moteur, regles, cal, FauxClient(cal))
    n = nb_signaux(moteur)
    r2 = lancer(moteur, regles, cal, FauxClient(cal), hhmm="20:00")
    assert r2.statut == "deja_fait" and nb_signaux(moteur) == n


def test_redemarrage_reprend_sans_perte(moteur, regles, cal):
    lancer(moteur, regles, cal, FauxClient(cal))
    # nouveau Scout (comme après un redémarrage du worker) : rien n'est refait ni perdu
    r = Scout(moteur, regles, cal, FauxClient(cal), horloge=horloge(JOUR, "21:00")).executer()
    assert r.statut == "deja_fait" and nb_signaux(moteur) == 2


# --- horaires et calendrier ----------------------------------------------
def test_avant_la_cloture_scout_attend(moteur, regles, cal):
    client = FauxClient(cal)
    r = lancer(moteur, regles, cal, client, hhmm="15:00")
    assert r.statut == "trop_tot" and client.appels == 0


def test_week_end_et_jour_ferie(moteur, regles, cal):
    assert lancer(moteur, regles, cal, FauxClient(cal), jour=date(2026, 11, 28)).statut == "repos"
    assert lancer(moteur, regles, cal, FauxClient(cal), jour=date(2026, 11, 18)).statut == "repos"


def test_annee_sans_calendrier_officiel(moteur, regles, cal):
    r = lancer(moteur, regles, cal, FauxClient(cal), jour=date(2027, 1, 4))
    assert r.statut == "panne" and etat_battement(moteur) == "orange"


# --- pannes de données ---------------------------------------------------
@pytest.mark.parametrize("erreur", [SourceIndisponible("HTTP 503"), FormatInattendu("format modifié")])
def test_source_en_panne_ou_format_change(moteur, regles, cal, erreur):
    r = lancer(moteur, regles, cal, FauxClient(cal, panne=erreur))
    assert r.statut == "panne" and r.signaux == []
    assert etat_battement(moteur) == "rouge"
    with moteur.connect() as c:   # pas marqué comme fait : le worker réessaiera
        assert c.execute(select(executions)).first() is None


def test_donnee_figee_ou_perimee(moteur, regles, cal):
    r = lancer(moteur, regles, cal, FauxClient(cal, live_seance=date(2026, 11, 26)))
    assert r.statut == "panne" and "périmée" in r.message


def test_deux_pages_en_desaccord(moteur, regles, cal):
    r = lancer(moteur, regles, cal, FauxClient(cal, live_ecart=3.0))
    assert r.signaux == [] and "incohérents" in r.blocages[0]["raison"]


# --- particularités de la Bourse -----------------------------------------
def test_valeur_suspendue(moteur, regles, cal):
    r = lancer(moteur, regles, cal, FauxClient(cal, statut="S"))
    assert r.signaux == [] and "SUSPENDUE" in r.blocages[0]["raison"]


def test_valeur_qui_ne_s_echange_plus(moteur, regles, cal):
    r = lancer(moteur, regles, cal, FauxClient(cal, statut="NT", derniere_seance=date(2026, 11, 23)))
    assert r.signaux == []
    assert any("illiquide" in a for a in r.alertes)


def test_cours_au_seuil_de_variation_bloque_le_signal(moteur, regles, cal):
    r = lancer(moteur, regles, cal, FauxClient(cal, variation=6.0))
    assert r.signaux == [] and all("seuil" in b["raison"] for b in r.blocages)
    with moteur.connect() as c:
        assert {s.statut for s in c.execute(select(signaux)).all()} == {"bloque"}


def test_filtre_prix_max_300(moteur, regles, cal):
    r = lancer(moteur, regles, cal, FauxClient(cal, closes=[x * 4 for x in serie_croisement()]))
    assert r.signaux == [] and r.blocages == []


def test_liquidite_insuffisante(moteur, regles, cal):
    r = lancer(moteur, regles, cal, FauxClient(cal, volume=1000.0))
    assert r.signaux == [] and "Liquidité insuffisante" in r.blocages[0]["raison"]


def test_historique_trop_court(moteur, regles, cal):
    closes = [10.0] * 30 + [9.0, 12.0]          # assez pour MM20, pas pour MM50
    r = lancer(moteur, regles, cal, FauxClient(cal, closes=closes))
    assert [s["regle"] for s in r.signaux] == ["Clôture au-dessus de la moyenne mobile 20 jours"]
    with moteur.connect() as c:
        assert c.execute(select(journal).where(journal.c.type == "historique_insuffisant")).first()


def test_journal_en_ajout_seul(moteur, regles, cal):
    lancer(moteur, regles, cal, FauxClient(cal))
    with pytest.raises(DatabaseError):
        with moteur.begin() as c:
            c.execute(text("UPDATE journal SET message = 'falsifié'"))
    with pytest.raises(DatabaseError):
        with moteur.begin() as c:
            c.execute(text("DELETE FROM journal"))


class ClientAvecTrou(FauxClient):
    def historique(self, ticker, fin, jours=200):
        barres = super().historique(ticker, fin, jours)
        del barres[-10]                                      # une séance manque dans la source
        return barres


def test_trou_de_donnees_dans_la_periode_bloque_la_moyenne(moteur, regles, cal):
    r = lancer(moteur, regles, cal, ClientAvecTrou(cal))
    assert r.signaux == []
    assert all("on ne comble pas les trous" in b["raison"] for b in r.blocages)


def test_volume_nul_aujourd_hui_pas_de_signal(moteur, regles, cal):
    r = lancer(moteur, regles, cal, FauxClient(cal, volume=0.0))
    assert r.signaux == [] and "Aucun échange" in r.blocages[0]["raison"]


class ClientHistoriqueEnPanne(FauxClient):
    def historique(self, ticker, fin, jours=200):
        raise SourceIndisponible("HTTP 502")


def test_historique_en_panne_analyse_a_refaire(moteur, regles, cal):
    r = lancer(moteur, regles, cal, ClientHistoriqueEnPanne(cal))
    assert r.statut == "partiel" and etat_battement(moteur) == "rouge"
    with moteur.connect() as c:
        assert c.execute(select(executions)).first() is None

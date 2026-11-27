from datetime import date, datetime, timezone

import pytest

from app.calendrier import CalendrierNonVerifie
from app.temps import exiger_utc, heure_casa_vers_utc, vers_casa


def test_weekend_et_seance(cal):
    assert cal.statut(date(2026, 11, 28)) == "weekend"          # samedi
    assert cal.est_jour_de_seance(date(2026, 11, 27))           # vendredi


def test_jour_ferie_confirme(cal):
    assert cal.statut(date(2026, 11, 18)) == "ferie"             # Fête de l'Indépendance


def test_fete_religieuse_non_confirmee_est_fermee(cal):
    assert cal.statut(date(2026, 3, 20)) == "ferie_non_confirme"  # Aïd Al Fitr estimé
    assert not cal.est_jour_de_seance(date(2026, 3, 20))
    assert cal.date_incertaine(date(2026, 3, 23))


def test_annee_non_verifiee_bloque(cal):
    with pytest.raises(CalendrierNonVerifie):
        cal.statut(date(2027, 1, 4))


def test_seance_suivante_saute_ferie_et_weekend(cal):
    assert cal.seance_suivante(date(2026, 11, 17)) == date(2026, 11, 19)
    assert cal.seance_suivante(date(2026, 11, 27)) == date(2026, 11, 30)


def test_aucune_seance_proposee_en_2027_sans_calendrier(cal):
    with pytest.raises(CalendrierNonVerifie):
        cal.seance_suivante(date(2026, 12, 31))


def test_reglement_j_plus_3(cal):
    # lundi 16/11 : 17, (18 férié), 19, 20
    assert cal.ajouter_seances(date(2026, 11, 16), 3) == date(2026, 11, 20)


def test_alerte_calendrier_annee_suivante(cal):
    assert cal.alerte_annee_suivante(date(2026, 12, 1)) is not None
    assert cal.alerte_annee_suivante(date(2026, 11, 27)) is None


def test_heure_sans_fuseau_refusee():
    with pytest.raises(ValueError):
        exiger_utc(datetime(2026, 11, 27, 12, 0))


def test_changement_d_heure_gere_par_la_base_officielle():
    # La base officielle des fuseaux donne UTC+1 le 15/04/2026 et UTC+0 le 27/11/2026 :
    # 15h30 à Casablanca ne correspond pas à la même heure UTC.
    assert heure_casa_vers_utc(date(2026, 4, 15), "15:30") == datetime(2026, 4, 15, 14, 30, tzinfo=timezone.utc)
    assert heure_casa_vers_utc(date(2026, 11, 27), "15:30") == datetime(2026, 11, 27, 15, 30, tzinfo=timezone.utc)
    assert vers_casa(datetime(2026, 4, 15, 23, 30, tzinfo=timezone.utc)).date() == date(2026, 4, 16)

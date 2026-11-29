"""Tests du mode BRVM (import manuel). Données FICTIVES uniquement."""
from __future__ import annotations

import os

os.environ["MARCHE"] = "BRVM"

import copy
from datetime import date, timedelta

import pytest

from app.calendrier import Calendrier
from app.config import charger_calendrier, charger_regles
from app.db import creer_moteur

JOUR = date(2026, 11, 27)   # vendredi, séance BRVM


@pytest.fixture
def cal():
    return Calendrier(charger_calendrier())


@pytest.fixture
def regles():
    r = copy.deepcopy(charger_regles())
    r["actions_surveillees"] = [{"ticker": "AAAA", "nom": "Société fictive A", "secteur": "Banques"},
                                {"ticker": "BBBB", "nom": "Société fictive B", "secteur": "Industrie"}]
    # ces tests portent sur la RÈGLE INITIALE (croisement MM20/50, stop fixe) : on la fige ici
    r["entree"]["moyennes_a_tester_jours"] = [20, 50]
    r["risque"]["stop_obligatoire"] = True
    r.pop("strategie", None)
    return r


@pytest.fixture
def regles_s2():
    """Règles réelles avec la stratégie S2 active (choisie le 29/11/2026)."""
    r = copy.deepcopy(charger_regles())
    r["actions_surveillees"] = [{"ticker": t, "nom": f"Société fictive {t}", "secteur": s}
                                for t, s in [("AAAA", "Banques"), ("BBBB", "Industrie"), ("CCCC", "Agro"),
                                             ("DDDD", "Services"), ("EEEE", "Télécoms"), ("FFFF", "Énergie")]]
    return r


@pytest.fixture
def moteur(tmp_path):
    return _moteur_de_test(tmp_path, "brvm.sqlite3")


def csv_fictif(cal, n=80, saut=False, jour=JOUR, avec_indice=True, volume=5000) -> bytes:
    """n séances fictives : AAAA baisse doucement puis croise sa moyenne le dernier jour."""
    seances, d = [], jour
    while len(seances) < n:                      # jours ouvrés ; calendrier officiel quand il est connu
        if d.weekday() < 5 and (not cal.annee_verifiee(d.year) or cal.est_jour_de_seance(d)):
            seances.append(d)
        d -= timedelta(days=1)
    seances.reverse()
    lignes = ["date;ticker;ouverture;plus_haut;plus_bas;cloture;volume_titres"]
    for i, d in enumerate(seances):
        a = 1000 - i * 2 if i < n - 1 else (1000 - (i - 1) * 2) * 1.07
        if saut and i == n // 2:
            a *= 1.30                                   # saut impossible (> 7,5 %)
        b = 2000 + (i % 5)
        lignes.append(f"{d};AAAA;{a:.0f};{a * 1.01:.0f};{a * 0.99:.0f};{a:.0f};{volume}")
        lignes.append(f"{d};BBBB;{b};{b + 5};{b - 5};{b};{volume}")
        if avec_indice:
            lignes.append(f"{d};BRVMC;;;;{400 + i * 0.1:.2f};")
    return "\n".join(lignes).encode()


def _moteur_de_test(tmp_path, nom):
    """SQLite par défaut ; Postgres si TEST_DATABASE_URL est défini (base remise à zéro à chaque test)."""
    import os
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        return creer_moteur(f"sqlite:///{tmp_path / nom}")
    from sqlalchemy import create_engine, text
    e = create_engine(url)
    with e.begin() as c:
        c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    e.dispose()
    return creer_moteur(url)

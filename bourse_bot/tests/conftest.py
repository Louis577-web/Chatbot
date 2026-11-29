"""Outils communs aux tests. Les données « synthétiques » ne servent QU'AUX tests
(elles ne sont jamais affichées ni enregistrées dans la vraie base)."""
from __future__ import annotations

import os

os.environ.setdefault("MARCHE", "BVC")   # ces tests portent sur la Bourse de Casablanca

import copy
import json
from datetime import date, datetime
from pathlib import Path

import pytest

from app.calendrier import Calendrier
from app.config import charger_calendrier, charger_regles
from app.data.bvc import Barre, CoursDirect, InstantaneLive, SourceIndisponible
from app.db import creer_moteur
from app.temps import heure_casa_vers_utc

FIXTURES = Path(__file__).parent / "fixtures"
JOUR = date(2026, 11, 27)  # vendredi, séance normale


@pytest.fixture
def regles():
    r = charger_regles()
    r = copy.deepcopy(r)
    r["actions_surveillees"] = [{"ticker": "AAA", "nom": "Test A", "secteur": "Banques"}]
    return r


@pytest.fixture
def cal():
    return Calendrier(charger_calendrier())


@pytest.fixture
def moteur(tmp_path):
    return _moteur_de_test(tmp_path, "test.sqlite3")


def horloge(jour: date = JOUR, hhmm: str = "16:30"):
    t = heure_casa_vers_utc(jour, hhmm)
    return lambda: t


def serie_croisement(n_barres: int = 70) -> list[float]:
    """Cours qui baissent doucement puis remontent fort le dernier jour :
    la dernière clôture passe au-dessus des moyennes 20 et 50 jours."""
    closes = [100 - i * 0.2 for i in range(n_barres - 1)]
    closes.append(closes[-1] * 1.08)
    return closes


class FauxClient:
    """Remplace le site de la Bourse dans les tests."""

    def __init__(self, cal: Calendrier, jour: date = JOUR, closes=None, statut="T", variation=1.0,
                 volume=5_000_000.0, live_seance=None, live_ecart=0.0, panne=None, derniere_seance=None):
        self.appels = 0
        self.cal, self.jour = cal, jour
        self.closes = closes if closes is not None else serie_croisement()
        self.statut, self.variation, self.volume = statut, variation, volume
        self.live_seance = live_seance or jour
        self.live_ecart, self.panne = live_ecart, panne
        self.derniere_seance = derniere_seance or jour

    def _verifier(self):
        self.appels += 1
        if self.panne:
            raise self.panne

    def historique(self, ticker, fin, jours=200):
        self._verifier()
        seances = self.cal.dernieres_seances(self.derniere_seance, len(self.closes))
        return [Barre(ticker, d, c, c * 1.01, c * 0.99, c, self.volume, 1000, 10)
                for d, c in zip(seances, self.closes)]

    def live(self):
        self._verifier()
        c = self.closes[-1] * (1 + self.live_ecart / 100)
        cd = CoursDirect("AAA", "TEST A", "Banques", self.statut, c, None, self.variation, self.volume, 10)
        return InstantaneLive(self.live_seance, True, {"AAA": cd})

    def indices(self):
        self._verifier()
        return {"MASI": 18000.0}


def lire_fixture(nom: str) -> str:
    return (FIXTURES / nom).read_text(encoding="utf-8")


def fixture_live() -> dict:
    return json.loads(lire_fixture("live_fictif.json"))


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

"""Lecture des fichiers de configuration (règles et calendrier)."""
from __future__ import annotations

from pathlib import Path

import yaml

BASE_DIR = Path(__file__).resolve().parent.parent
from .marche import MARCHE, MARCHES

CHEMIN_REGLES = BASE_DIR / "config" / MARCHES[MARCHE]["regles"]
CHEMIN_CALENDRIER = BASE_DIR / "config" / MARCHES[MARCHE]["calendrier"]


class ErreurConfig(Exception):
    """Le fichier de règles est incomplet ou incohérent."""


_CLES_OBLIGATOIRES = [
    ("capital", "depart_mad"),
    ("filtres", "prix_max_par_action_mad"),
    ("filtres", "part_max_du_volume_moyen_pct"),
    ("filtres", "volume_moyen_jours"),
    ("filtres", "alerte_si_aucun_echange_seances"),
    ("entree", "moyennes_a_tester_jours"),
    ("risque", "risque_par_trade_pct"),
    ("donnees", "ecart_max_entre_sources_pct"),
]


def charger_regles(chemin: Path | str | None = None) -> dict:
    with open(chemin or CHEMIN_REGLES, encoding="utf-8") as f:
        regles = yaml.safe_load(f)
    for section, cle in _CLES_OBLIGATOIRES:
        if regles.get(section, {}).get(cle) is None:
            raise ErreurConfig(f"Règle manquante : {section}.{cle}")
    if regles.get("marche", {}).get("bourse") != MARCHE:
        raise ErreurConfig(f"Ce fichier de règles n'est pas celui du marché actif ({MARCHE}).")
    return regles


def charger_calendrier(chemin: Path | str | None = None) -> dict:
    with open(chemin or CHEMIN_CALENDRIER, encoding="utf-8") as f:
        return yaml.safe_load(f)


def stop_le_plus_serre_pct(regles: dict) -> float:
    """Plus petit stop (en valeur absolue) parmi les jeux testés : c'est lui qui
    donne la plus grosse taille de position, donc le cas le plus exigeant."""
    stops = [abs(j["stop_pct"]) for j in regles["sorties_a_tester"].values()]
    return min(stops)

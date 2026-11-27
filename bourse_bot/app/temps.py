"""Heures : tout est stocké en UTC, affiché à l'heure de Casablanca.

L'heure légale marocaine change (Ramadan notamment) : on s'appuie sur la base
officielle des fuseaux horaires (zoneinfo / tzdata) au lieu d'un décalage fixe.
"""
from __future__ import annotations

from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

TZ_CASA = ZoneInfo("Africa/Casablanca")


def maintenant_utc() -> datetime:
    return datetime.now(timezone.utc)


def exiger_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValueError("Heure sans fuseau refusée : toutes les heures doivent être en UTC.")
    return dt.astimezone(timezone.utc)


def vers_casa(dt: datetime) -> datetime:
    return exiger_utc(dt).astimezone(TZ_CASA)


def iso_utc(dt: datetime) -> str:
    return exiger_utc(dt).isoformat(timespec="seconds")


def heure_casa_vers_utc(jour: date, hhmm: str) -> datetime:
    """Convertit une heure locale de Casablanca (ex. '15:30') en UTC pour ce jour-là."""
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime.combine(jour, time(h, m), tzinfo=TZ_CASA).astimezone(timezone.utc)


def affichage_casa(dt: datetime) -> str:
    return vers_casa(dt).strftime("%d/%m/%Y %H:%M (heure de Casablanca)")

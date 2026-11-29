"""Calendrier des séances de la Bourse de Casablanca.

Principe de prudence : une année non vérifiée lève CalendrierNonVerifie
(aucune devinette), et une fête religieuse non confirmée compte comme fermée.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


class CalendrierNonVerifie(Exception):
    """Le calendrier officiel de cette année n'est pas renseigné / vérifié."""


class Calendrier:
    def __init__(self, data: dict):
        self.data = data
        self._feries: dict[date, dict] = {}
        for annee, contenu in (data.get("annees") or {}).items():
            for j in contenu.get("jours_feries") or []:
                d = j["date"] if isinstance(j["date"], date) else date.fromisoformat(str(j["date"]))
                self._feries[d] = j
        self.horaires = data.get("horaires_normaux", {})
        self.tz = ZoneInfo(data.get("fuseau", "Africa/Casablanca"))
        rm = data.get("regles_marche") or {}
        self.seuil_variation_pct = float(rm.get("seuil_variation_prudent_pct", 6.0))
        self.delai_reglement = int(rm.get("reglement_livraison_seances", 3))
        self.decimales_prix = int(rm.get("decimales_prix", 2))

    # --- heures du marché (le jour de séance se juge dans le fuseau de la Bourse) ---
    def local(self, dt: datetime) -> datetime:
        if dt.tzinfo is None:
            raise ValueError("Heure sans fuseau refusée.")
        return dt.astimezone(self.tz)

    def heure_vers_utc(self, jour: date, hhmm: str) -> datetime:
        h, m = (int(x) for x in hhmm.split(":"))
        return datetime.combine(jour, time(h, m), tzinfo=self.tz).astimezone(timezone.utc)

    # --- vérifications -------------------------------------------------
    def annee_verifiee(self, annee: int) -> bool:
        contenu = (self.data.get("annees") or {}).get(annee)
        return bool(contenu and contenu.get("verifie"))

    def _exiger_annee(self, d: date) -> None:
        if not self.annee_verifiee(d.year):
            raise CalendrierNonVerifie(
                f"Le calendrier officiel {d.year} de la Bourse n'est pas encore renseigné : "
                "impossible de savoir si la Bourse est ouverte ce jour-là."
            )

    def horaires_du_jour(self, d: date) -> dict:
        """Horaires de la séance du jour d : ceux du Ramadan si d tombe dans une période
        déclarée, sinon les horaires normaux. Renvoie aussi 'ouverture' et 'cloture' (HH:MM)."""
        h = self.horaires
        for per in (self.data.get("horaires_ramadan") or {}).get("periodes") or []:
            deb = per["debut"] if isinstance(per["debut"], date) else date.fromisoformat(str(per["debut"]))
            fin = per["fin"] if isinstance(per["fin"], date) else date.fromisoformat(str(per["fin"]))
            if deb <= d <= fin:
                h = per
                break
        return {**h, "ouverture": h["continu"].split("-")[0], "cloture": h["fixing_cloture"].split("-")[1],
                "ramadan": h is not self.horaires}

    def ramadan_sans_horaires(self, d: date) -> bool:
        """Vrai si d est probablement en Ramadan (dans les 30 jours avant l'Aïd Al Fitr du
        calendrier) alors qu'aucun horaire de Ramadan n'est saisi : les horaires sont incertains."""
        if self.horaires_du_jour(d)["ramadan"]:
            return False
        for j, f in self._feries.items():
            if "fitr" in f["nom"].lower() and timedelta(days=0) < j - d <= timedelta(days=30):
                return True
        return False

    def horaires_verifies(self) -> bool:
        return bool(self.horaires.get("verifie"))

    # --- statut d'un jour ---------------------------------------------
    def ferie(self, d: date) -> dict | None:
        return self._feries.get(d)

    def statut(self, d: date) -> str:
        """'weekend', 'ferie', 'ferie_non_confirme' ou 'seance'."""
        if d.weekday() >= 5:
            return "weekend"
        self._exiger_annee(d)
        f = self.ferie(d)
        if f is None:
            return "seance"
        return "ferie" if f.get("confirme", False) else "ferie_non_confirme"

    def est_jour_de_seance(self, d: date) -> bool:
        return self.statut(d) == "seance"

    def date_incertaine(self, d: date) -> bool:
        """Vrai si une fête religieuse non confirmée tombe à ±2 jours (elle peut bouger)."""
        for delta in range(-2, 3):
            f = self.ferie(d + timedelta(days=delta))
            if f and not f.get("confirme", False):
                return True
        return False

    def seance_suivante(self, d: date) -> date:
        j = d + timedelta(days=1)
        for _ in range(30):
            if self.est_jour_de_seance(j):
                return j
            j += timedelta(days=1)
        raise CalendrierNonVerifie("Aucune séance trouvée dans les 30 jours suivants.")

    def ajouter_seances(self, d: date, n: int) -> date:
        """Date située n séances après d (ex. règlement-livraison J+3)."""
        j = d
        for _ in range(n):
            j = self.seance_suivante(j)
        return j

    def seances_entre(self, debut: date, fin: date) -> list[date]:
        """Séances de debut à fin inclus."""
        res, j = [], debut
        while j <= fin:
            if self.est_jour_de_seance(j):
                res.append(j)
            j += timedelta(days=1)
        return res

    def dernieres_seances(self, fin: date, n: int) -> list[date]:
        """Les n dernières séances jusqu'à fin inclus (ordre chronologique)."""
        res, j = [], fin
        for _ in range(n * 3 + 30):
            if len(res) == n:
                break
            if self.est_jour_de_seance(j):
                res.append(j)
            j -= timedelta(days=1)
        return list(reversed(res))

    def alerte_annee_suivante(self, aujourd_hui: date) -> str | None:
        if aujourd_hui.month == 12 and not self.annee_verifiee(aujourd_hui.year + 1):
            return (
                f"Le calendrier {aujourd_hui.year + 1} de la Bourse n'est pas encore renseigné. "
                f"Sans lui, aucun ticket ne sera possible à partir du 1er janvier {aujourd_hui.year + 1}."
            )
        return None

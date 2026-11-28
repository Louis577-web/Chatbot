"""Connexion au dashboard : un seul utilisateur, identifiants dans les variables
d'environnement (jamais dans le code). Blocage après 5 essais ratés."""
from __future__ import annotations

import hmac
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta

LONGUEUR_MIN_MOT_DE_PASSE = 12
ESSAIS_MAX = 5
DUREE_BLOCAGE = timedelta(minutes=15)


class ConfigurationManquante(Exception):
    pass


@dataclass
class ConfigAuth:
    utilisateur: str
    mot_de_passe: str
    secret_session: str
    cookie_securise: bool = True

    @classmethod
    def depuis_env(cls) -> "ConfigAuth":
        u, p, s = (os.environ.get(k, "") for k in ("DASHBOARD_UTILISATEUR", "DASHBOARD_MOT_DE_PASSE", "SESSION_SECRET"))
        if not (u and p and s):
            raise ConfigurationManquante(
                "DASHBOARD_UTILISATEUR, DASHBOARD_MOT_DE_PASSE et SESSION_SECRET doivent être définis dans .env")
        cfg = cls(u, p, s, os.environ.get("COOKIE_SECURISE", "true").lower() != "false")
        cfg.verifier()
        return cfg

    def verifier(self) -> None:
        if len(self.mot_de_passe) < LONGUEUR_MIN_MOT_DE_PASSE:
            raise ConfigurationManquante(f"Mot de passe trop court (minimum {LONGUEUR_MIN_MOT_DE_PASSE} caractères).")
        if len(self.secret_session) < 32:
            raise ConfigurationManquante("SESSION_SECRET trop court (minimum 32 caractères).")


@dataclass
class Verrou:
    echecs: list[datetime] = field(default_factory=list)
    bloque_jusqu_a: datetime | None = None

    def est_bloque(self, maintenant: datetime) -> bool:
        return self.bloque_jusqu_a is not None and maintenant < self.bloque_jusqu_a

    def echec(self, maintenant: datetime) -> bool:
        """Enregistre un échec ; renvoie True si le compte vient d'être bloqué."""
        self.echecs = [t for t in self.echecs if maintenant - t < DUREE_BLOCAGE] + [maintenant]
        if len(self.echecs) >= ESSAIS_MAX:
            self.bloque_jusqu_a, self.echecs = maintenant + DUREE_BLOCAGE, []
            return True
        return False

    def reussite(self) -> None:
        self.echecs, self.bloque_jusqu_a = [], None


def identifiants_valides(cfg: ConfigAuth, utilisateur: str, mot_de_passe: str) -> bool:
    ok_u = hmac.compare_digest(utilisateur.encode(), cfg.utilisateur.encode())
    ok_p = hmac.compare_digest(mot_de_passe.encode(), cfg.mot_de_passe.encode())
    return ok_u and ok_p

"""Worker 24h/24 : réveille Scout après chaque clôture et envoie un battement de cœur.

    python -m app.worker
"""
from __future__ import annotations

import logging
import signal
import time
from datetime import timedelta

from .agents.scout import NOM as SCOUT, Scout
from .calendrier import Calendrier
from .config import charger_calendrier, charger_regles
from .data.bvc import ClientBVC
from .db import battre, creer_moteur, journaliser
from .temps import maintenant_utc

INTERVALLE_S = 60
REESSAI_APRES_PANNE = timedelta(minutes=30)

logging.basicConfig(level=logging.INFO, format='{"t":"%(asctime)s","niveau":"%(levelname)s","msg":"%(message)s"}')
log = logging.getLogger("worker")
_arret = False


def _stop(*_):
    global _arret
    _arret = True


def main() -> None:
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    moteur = creer_moteur()
    client = ClientBVC()
    derniere_tentative = None
    while not _arret:
        maintenant = maintenant_utc()
        battre(moteur, maintenant, "worker", "vert", "Worker actif")
        if derniere_tentative is None or maintenant - derniere_tentative >= REESSAI_APRES_PANNE:
            try:
                regles, cal = charger_regles(), Calendrier(charger_calendrier())
                r = Scout(moteur, regles, cal, client).executer()
                if r.statut in {"panne", "partiel"}:
                    derniere_tentative = maintenant      # on réessaiera dans 30 min
                else:
                    derniere_tentative = None
                if r.statut in {"termine", "partiel", "panne"}:
                    log.info(r.message)
            except Exception as e:  # un crash de Scout ne doit jamais tuer le worker
                derniere_tentative = maintenant
                battre(moteur, maintenant, SCOUT, "rouge", f"Erreur inattendue : {type(e).__name__}")
                journaliser(moteur, maintenant, SCOUT, "erreur", f"Erreur inattendue : {e!r}")
                log.exception("Scout a échoué")
        time.sleep(INTERVALLE_S)


if __name__ == "__main__":
    main()

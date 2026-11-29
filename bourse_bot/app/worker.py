"""Worker 24h/24 : appelle le chef d'orchestre chaque minute et envoie un battement de cœur.
Un crash d'un agent ne tue jamais le worker ; l'hébergeur redémarre le conteneur s'il s'arrête.

    python -m app.worker
"""
from __future__ import annotations

import logging
import signal
import time

from .calendrier import Calendrier
from .config import charger_calendrier, charger_regles
from .data.fabrique import client_marche
from .db import battre, creer_moteur, journaliser
from .orchestre import Etat, cycle
from .telegram import Telegram
from .temps import maintenant_utc

INTERVALLE_S = 60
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
    client, tg, etat = client_marche(moteur), Telegram.depuis_env(), Etat()
    log.info("Worker démarré. Telegram %s.", "configuré" if tg else "NON configuré")
    while not _arret:
        maintenant = maintenant_utc()
        battre(moteur, maintenant, "worker", "vert", "Worker actif")
        try:
            cycle(moteur, charger_regles(), Calendrier(charger_calendrier()), client, tg, maintenant, etat)
        except Exception as e:
            battre(moteur, maintenant, "worker", "rouge", f"Erreur : {type(e).__name__}")
            journaliser(moteur, maintenant, "worker", "erreur", f"Erreur inattendue : {e!r}")
            log.exception("Cycle en erreur")
        for _ in range(INTERVALLE_S):
            if _arret:
                break
            time.sleep(1)


if __name__ == "__main__":
    main()

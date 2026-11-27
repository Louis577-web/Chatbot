"""Double verrou du mode RÉEL.

Le mode RÉEL n'est actif QUE si :
  1. la variable d'environnement MODE_REEL vaut exactement « true », ET
  2. la phrase « go live » a été tapée exactement dans le dashboard.
Sinon tout reste en PAPER et chaque ticket porte « PAPER – NE PAS SAISIR ».
"""
from __future__ import annotations

PHRASE_GO_LIVE = "go live"
MENTION_PAPER = "PAPER – NE PAS SAISIR"


def mode_reel_actif(valeur_env: str | None, phrase_saisie: str | None) -> bool:
    return (valeur_env or "").strip().lower() == "true" and phrase_saisie == PHRASE_GO_LIVE


def mode_courant(valeur_env: str | None, phrase_saisie: str | None) -> str:
    return "REEL" if mode_reel_actif(valeur_env, phrase_saisie) else "PAPER"

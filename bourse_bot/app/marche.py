"""Marché actif (variable d'environnement MARCHE : BRVM par défaut, ou BVC).
Chaque marché a sa devise, son fuseau, son fichier de règles et son calendrier."""
from __future__ import annotations

import os

MARCHES = {
    "BVC": {"nom": "Bourse de Casablanca", "devise": "MAD", "regles": "regles.yaml",
            "calendrier": "calendrier_bvc.yaml"},
    "BRVM": {"nom": "BRVM (Abidjan)", "devise": "FCFA", "regles": "regles_brvm.yaml",
             "calendrier": "calendrier_brvm.yaml"},
}
MARCHE = os.environ.get("MARCHE", "BRVM").upper()
if MARCHE not in MARCHES:
    raise ValueError(f"Marché inconnu : {MARCHE} (choix : {', '.join(MARCHES)})")
DEVISE = MARCHES[MARCHE]["devise"]
NOM_MARCHE = MARCHES[MARCHE]["nom"]

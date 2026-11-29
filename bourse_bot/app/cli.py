"""Commandes simples :
    python -m app.cli init     # crée la base et le portefeuille fictif (dépôt de départ)
    python -m app.cli scout    # lance Scout une fois maintenant
    python -m app.cli etat     # affiche l'état des agents, les signaux et le portefeuille
"""
from __future__ import annotations

import sys

from sqlalchemy import select

from .agents.scout import Scout
from .calendrier import Calendrier
from .config import charger_calendrier, charger_regles
from .data.fabrique import client_marche
from .db import battements, creer_moteur, signaux
from .portefeuille import Portefeuille
from .temps import affichage_casa, maintenant_utc
from .marche import DEVISE


def _contexte():
    regles = charger_regles()
    cal = Calendrier(charger_calendrier())
    return regles, cal, creer_moteur()


def init() -> None:
    regles, cal, moteur = _contexte()
    pf = Portefeuille(moteur, cal, "PAPER")
    if pf.operations():
        print("Portefeuille fictif déjà initialisé.")
    else:
        pf.deposer(regles["capital"]["depart_mad"], maintenant_utc(),
                   raison="Capital de départ du portefeuille fictif", source="regles.yaml (capital.depart_mad)")
        print(f"Portefeuille fictif créé avec {regles['capital']['depart_mad']} {DEVISE}.")


def scout() -> None:
    regles, cal, moteur = _contexte()
    r = Scout(moteur, regles, cal, client_marche(moteur)).executer()
    print(r.message)
    for s in r.signaux:
        print(f"  SIGNAL  {s['ticker']:4} {s['raison']}")
    for b in r.blocages:
        print(f"  BLOQUÉ  {b['ticker'] or '-':4} {b['raison']}")
    for a in r.alertes:
        print(f"  ALERTE  {a}")


def etat() -> None:
    regles, cal, moteur = _contexte()
    with moteur.connect() as c:
        for b in c.execute(select(battements)).mappings():
            print(f"[{b['etat'].upper():6}] {b['agent']:8} dernier battement {b['dernier_utc']} UTC — {b['message']}")
        for s in c.execute(select(signaux).order_by(signaux.c.id.desc()).limit(20)).mappings():
            print(f"  {s['seance']} {s['ticker']:4} {s['statut']:6} {s['regle']}")
    pf = Portefeuille(moteur, cal, "PAPER")
    print(f"Mode PAPER — cash {pf.cash_total():.2f} {DEVISE}, positions : {len(pf.positions())}")
    print("Heure :", affichage_casa(maintenant_utc()))


if __name__ == "__main__":
    {"init": init, "scout": scout, "etat": etat}[sys.argv[1] if len(sys.argv) > 1 else "etat"]()

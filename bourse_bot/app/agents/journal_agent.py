"""JOURNAL — rédige la revue hebdomadaire à partir de la base (texte déterministe, sans IA).
L'enregistrement de chaque événement se fait au fil de l'eau via db.journaliser()."""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta

from sqlalchemy import insert, select
from sqlalchemy.engine import Engine

from ..calendrier import Calendrier
from ..db import journal, propositions, revues, signaux
from ..portefeuille import Portefeuille
from ..temps import iso_utc
from .. import vues
from ..marche import DEVISE

NOM = "journal"


def rediger_revue(moteur: Engine, cal: Calendrier, pf: Portefeuille, lundi: date, quand: datetime,
                  regles_validees: list | None = None) -> str:
    vendredi = lundi + timedelta(days=4)
    with moteur.connect() as c:
        sig = c.execute(select(signaux).where(signaux.c.seance.between(lundi, vendredi))).mappings().all()
        props = c.execute(select(propositions).where(propositions.c.seance_visee.between(lundi, vendredi + timedelta(days=3)))).mappings().all()
        blocs = c.execute(select(journal).where(journal.c.type == "blocage",
                                                journal.c.horodatage_utc.between(lundi.isoformat(), (vendredi + timedelta(days=1)).isoformat()))).mappings().all()
    ops = [o for o in vues.operations_enrichies(pf.operations()) if lundi <= o["jour_casa"] <= vendredi]
    courbe = vues.courbe_valeur(moteur, pf.operations(), cal, vendredi)
    p = vues.pnl(courbe)
    statuts = Counter(x["statut"] for x in props)
    raisons = Counter(b["message"].split(" : ")[0][:60] for b in blocs)
    def mad(v): return "—" if v is None else f"{v:+.2f} {DEVISE}"
    lignes = [
        f"REVUE DE LA SEMAINE du {lundi:%d/%m/%Y} au {vendredi:%d/%m/%Y} (mode PAPER)",
        f"• Résultat de la semaine : {mad(p['semaine_net'])} net ({mad(p['semaine_brut'])} brut). Total depuis le début : {mad(p['total_net'])} net.",
        f"• Signaux de Scout : {len(sig)} ({sum(1 for s in sig if s['statut'] == 'actif')} actifs, {sum(1 for s in sig if s['statut'] == 'bloque')} bloqués).",
        f"• Propositions : {len(props)} — " + (", ".join(f"{k.lower()} {v}" for k, v in statuts.items()) or "aucune") + ".",
        f"• Opérations : {len(ops)}. Gains/pertes réalisés : {mad(sum(o['pnl_realise'] or 0 for o in ops))}.",
        "• Principaux blocages : " + ("; ".join(f"{k} ({v})" for k, v in raisons.most_common(3)) or "aucun") + ".",
    ]
    if not regles_validees:
        lignes.append("• Rappel : aucune de tes règles n'est validée par Lab. Les résultats PAPER servent à apprendre, pas à prouver.")
    texte = "\n".join(lignes)
    with moteur.begin() as c:
        if not c.execute(select(revues.c.id).where(revues.c.semaine == lundi)).first():
            c.execute(insert(revues).values(semaine=lundi, cree_le_utc=iso_utc(quand), texte=texte))
    return texte

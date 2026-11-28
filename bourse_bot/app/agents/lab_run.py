"""Exécution complète de Lab sur les données officielles, et enregistrement des résultats."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta

from sqlalchemy import insert
from sqlalchemy.engine import Engine

from ..data.bvc import SOURCE_NOM, ClientBVC
from ..data.masi import SourceMasi
from ..db import backtests, battre, journaliser
from ..temps import iso_utc, maintenant_utc, vers_casa
from .lab import HYPOTHESES, alertes, construire_params, decouper_periodes, simuler

NOM = "lab"


def executer_lab(moteur: Engine, regles: dict, client: ClientBVC, source_masi: SourceMasi,
                 horloge=maintenant_utc) -> dict:
    maintenant = horloge()
    fin = vers_casa(maintenant).date()
    jours = int(regles.get("lab", {}).get("annees_historique", 3) * 365)
    barres = {}
    for a in regles["actions_surveillees"]:
        barres[a["ticker"]] = client.historique(a["ticker"], fin=fin, jours=jours)
    secteurs = {a["ticker"]: a["secteur"] for a in regles["actions_surveillees"]}
    seances = sorted({b.seance for bs in barres.values() for b in bs})
    (d_is, f_is), (d_oos, f_oos) = decouper_periodes(seances)

    masi = {}
    for d in (d_is, f_is, d_oos, f_oos):
        masi[d] = source_masi.valeur_au(d)

    def rend_masi(a, b):
        return round((masi[b].valeur / masi[a].valeur - 1) * 100, 2)

    lot = uuid.uuid4().hex[:12]
    source = (f"{SOURCE_NOM}, cours ajustés du {seances[0]:%d/%m/%Y} au {seances[-1]:%d/%m/%Y} "
              f"({len(seances)} séances, {len(barres)} valeurs)")
    resume = []
    for p in construire_params(regles):
        r_is = simuler(barres, secteurs, p, d_is, f_is).metriques()
        r_oos = simuler(barres, secteurs, p, d_oos, f_oos).metriques()
        m_is, m_oos = rend_masi(d_is, f_is), rend_masi(d_oos, f_oos)
        al = alertes(r_is, r_oos, m_oos)
        with moteur.begin() as c:
            for periode, (deb, fi), met, rm in (("entrainement", (d_is, f_is), r_is, m_is),
                                                 ("verification", (d_oos, f_oos), r_oos, m_oos)):
                c.execute(insert(backtests).values(
                    lot=lot, cree_le_utc=iso_utc(maintenant), combinaison=p.nom, periode=periode, debut=deb, fin=fi,
                    metriques=json.dumps(met, default=str), masi_rend_pct=rm,
                    masi_source=f"{masi[deb].source} → {masi[fi].source}", alertes=json.dumps(al, ensure_ascii=False),
                    hypotheses=json.dumps(HYPOTHESES, ensure_ascii=False), source=source))
        resume.append({"combinaison": p.nom, "is": r_is, "oos": r_oos, "masi_is": m_is, "masi_oos": m_oos, "alertes": al})
    msg = f"Backtest terminé : {len(resume)} combinaisons, lot {lot}."
    journaliser(moteur, maintenant, NOM, "backtest", msg, details={"lot": lot, "source": source})
    battre(moteur, maintenant, NOM, "vert", msg)
    return {"lot": lot, "source": source, "periodes": ((d_is, f_is), (d_oos, f_oos)), "resume": resume}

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
from .lab import alertes, construire_params, decouper_periodes, hypotheses, simuler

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
                    hypotheses=json.dumps(hypotheses(regles, "MASI Rentabilité Net (dividendes réinvestis nets d'impôt), résumés hebdomadaires officiels"), ensure_ascii=False), source=source))
        resume.append({"combinaison": p.nom, "is": r_is, "oos": r_oos, "masi_is": m_is, "masi_oos": m_oos, "alertes": al})
    msg = f"Backtest terminé : {len(resume)} combinaisons, lot {lot}."
    journaliser(moteur, maintenant, NOM, "backtest", msg, details={"lot": lot, "source": source})
    battre(moteur, maintenant, NOM, "vert", msg)
    return {"lot": lot, "source": source, "periodes": ((d_is, f_is), (d_oos, f_oos)), "resume": resume}


def executer_lab_local(moteur: Engine, regles: dict, cal, horloge=maintenant_utc) -> dict:
    """Lab sur les cours IMPORTÉS (mode BRVM). Écarte les valeurs dont l'historique contient
    une variation impossible (> seuil du marché) : dividende/fractionnement non ajusté probable."""
    from sqlalchemy import select
    from ..data.base_locale import ClientBaseLocale
    from ..data.import_cours import sauts_suspects
    from ..db import indices
    maintenant = horloge()
    fin = cal.local(maintenant).date()
    cl = ClientBaseLocale(moteur)
    barres, exclus = {}, {}
    for a in regles["actions_surveillees"]:
        h = cl.historique(a["ticker"], fin=fin, jours=int(regles.get("lab", {}).get("annees_historique", 3) * 366))
        sauts = sauts_suspects([b for b in h if b.cloture], cal.seuil_variation_pct)
        if sauts:
            exclus[a["ticker"]] = sauts
        elif h:
            barres[a["ticker"]] = h
    if not barres:
        raise ValueError("Aucune valeur exploitable : importe l'historique de tes actions (page « Import des cours »).")
    code = cal.data.get("indice_reference", "MASI")
    with moteur.connect() as c:
        serie = [(r.seance, r.valeur, r.source) for r in c.execute(
            select(indices).where(indices.c.code == code).order_by(indices.c.seance))]
    secteurs = {a["ticker"]: a["secteur"] for a in regles["actions_surveillees"]}
    seances = sorted({b.seance for bs in barres.values() for b in bs})
    if len(seances) < 120:
        raise ValueError(f"Historique trop court ({len(seances)} séances) : il en faut au moins 120 pour un test honnête.")
    (d_is, f_is), (d_oos, f_oos) = decouper_periodes(seances)

    def indice_au(d):
        av = [x for x in serie if x[0] <= d]
        return av[-1] if av else None

    def rend(a, b):
        ia, ib = indice_au(a), indice_au(b)
        return (round((ib[1] / ia[1] - 1) * 100, 2), f"{code} du {ia[0]:%d/%m/%Y} au {ib[0]:%d/%m/%Y} ({ib[2]})") \
            if ia and ib and ia[0] < ib[0] else (None, f"{code} indisponible sur la période")

    lot = uuid.uuid4().hex[:12]
    source = (f"Cours importés manuellement du {seances[0]:%d/%m/%Y} au {seances[-1]:%d/%m/%Y} "
              f"({len(seances)} séances, {len(barres)} valeurs)"
              + (f" — valeurs ÉCARTÉES (sauts impossibles) : {', '.join(exclus)}" if exclus else ""))
    lib = (f"{code} (indice de PRIX : dividendes non inclus, ce qui avantage la stratégie dans la comparaison)"
           if code == "BRVMC" else code)
    resume = []
    for p in construire_params(regles, cal.delai_reglement):
        r_is = simuler(barres, secteurs, p, d_is, f_is).metriques()
        r_oos = simuler(barres, secteurs, p, d_oos, f_oos).metriques()
        (m_is, s_is), (m_oos, s_oos) = rend(d_is, f_is), rend(d_oos, f_oos)
        al = alertes(r_is, r_oos, m_oos)
        if m_oos is None:
            al.append("Indice de référence indisponible : comparaison impossible — importe aussi l'indice.")
        with moteur.begin() as c:
            for periode, (deb, fi), met, rm, sm in (("entrainement", (d_is, f_is), r_is, m_is, s_is),
                                                     ("verification", (d_oos, f_oos), r_oos, m_oos, s_oos)):
                c.execute(insert(backtests).values(
                    lot=lot, cree_le_utc=iso_utc(maintenant), combinaison=p.nom, periode=periode, debut=deb, fin=fi,
                    metriques=json.dumps(met, default=str), masi_rend_pct=rm, masi_source=sm,
                    alertes=json.dumps(al, ensure_ascii=False),
                    hypotheses=json.dumps(hypotheses(regles, lib), ensure_ascii=False), source=source))
        resume.append({"combinaison": p.nom, "is": r_is, "oos": r_oos, "masi_is": m_is, "masi_oos": m_oos, "alertes": al})
    msg = f"Backtest terminé : {len(resume)} combinaisons, lot {lot}." + (f" Valeurs écartées : {', '.join(exclus)}." if exclus else "")
    journaliser(moteur, maintenant, NOM, "backtest", msg, details={"lot": lot, "source": source, "exclus": exclus})
    battre(moteur, maintenant, NOM, "vert", msg)
    return {"lot": lot, "source": source, "exclus": exclus, "periodes": ((d_is, f_is), (d_oos, f_oos)), "resume": resume}

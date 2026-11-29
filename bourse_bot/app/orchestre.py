"""Chef d'orchestre : appelé chaque minute par le worker. Fait travailler chaque agent
à son moment, dans le bon ordre. Chaque agent garde UN seul travail."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy import insert, select
from sqlalchemy.engine import Engine

from .agents.coordinateur import Coordinateur
from .agents.journal_agent import rediger_revue
from .agents.scout import NOM as SCOUT, Scout
from .agents.shield import verifier_limites_pertes
from .agents.ticket import Contexte, executer_paper, expirer, propositions_sortie, verifier_stops, \
    creer_propositions_achat
from .calendrier import Calendrier, CalendrierNonVerifie
from .data.bvc import ClientBVC, FormatInattendu, SourceIndisponible
from .db import barres, battre, executions, journaliser
from .mode import mode_courant
from .portefeuille import Portefeuille
from .telegram import Telegram
from .temps import iso_utc, vers_casa
from . import vues

INTERVALLE_STOPS = timedelta(minutes=15)


def cle_relance_stop(alerte: str, local: datetime, minutes: int) -> str:
    """Une alerte de stop par tranche de `minutes` : tant que je n'ai pas réagi, je suis RELANCÉ."""
    tranche = (local.hour * 60 + local.minute) // minutes
    return f"stop-{hashlib.sha1(alerte[:60].encode()).hexdigest()[:12]}-{local:%Y%m%d}-{tranche}"


@dataclass
class Etat:
    derniere_verif_stops: datetime | None = None
    derniere_tentative_scout: datetime | None = None


def cycle(moteur: Engine, regles: dict, cal: Calendrier, client: ClientBVC, tg: Telegram | None,
          quand: datetime, etat: Etat) -> None:
    mode = mode_courant(os.environ.get("MODE_REEL"), None)
    ctx = Contexte(moteur, regles, cal, Portefeuille(moteur, cal, mode), mode)
    coord = Coordinateur(ctx, tg)
    battre(moteur, quand, "coordinateur", "vert", "Actif")

    # 1. réponses de l'utilisateur, expirations, demandes d'accord
    coord.traiter_reponses(quand)
    for msg in expirer(ctx, quand):
        coord.poster(quand, "⏰ Expiration", msg, "urgent", cle="exp-" + hashlib.sha1(msg.encode()).hexdigest()[:16])
    coord.demander_accords(quand)

    # 2. agents silencieux
    for a in vues.etat_agents(moteur, quand, regles["surveillance"]["alerte_silence_agent_minutes"]):
        if a["etat"] == "rouge" and a["agent"] not in {"lab", "coordinateur"} and a["dernier_utc"] is not None:
            coord.poster(quand, f"🔴 Agent {a['agent']} en alerte", a["message"], "urgent",
                         cle=f"silence-{a['agent']}-{quand:%Y%m%d%H}")

    local = cal.local(quand)
    try:
        jour_seance = cal.est_jour_de_seance(local.date())
    except CalendrierNonVerifie as e:
        coord.poster(quand, "🔴 Calendrier manquant", str(e), "urgent", cle=f"cal-{local:%Y%m%d}")
        return
    alerte_cal = cal.alerte_annee_suivante(local.date())
    if alerte_cal:
        coord.poster(quand, "📅 Calendrier de l'année prochaine", alerte_cal, "info", cle=f"calan-{local:%Y%m}")

    if jour_seance and cal.ramadan_sans_horaires(local.date()):
        coord.poster(quand, "🌙 Horaires du Ramadan inconnus",
                     "La séance tombe probablement pendant le Ramadan, mais les horaires aménagés ne sont pas "
                     "saisis dans calendrier_bvc.yaml. Les heures de surveillance peuvent être fausses : "
                     "vérifie l'avis de la Bourse.", "urgent", cle=f"ramadan-{local:%Y%m%d}")

    # 3. en séance : surveillance des stops toutes les 15 minutes
    h_jour = cal.horaires_du_jour(local.date())
    debut, fin = h_jour["ouverture"], h_jour["cloture"]
    en_seance = jour_seance and debut <= local.strftime("%H:%M") <= fin
    if en_seance and ctx.pf.positions() and not getattr(client, "temps_reel", True):
        coord.poster(quand, "⚠️ Stops non surveillés en séance",
                     "Mode import manuel : le bot ne voit pas les cours pendant la séance. Tes stops ne sont vérifiés "
                     "qu'après l'import du soir. Place un ordre stop chez ta SGI si elle le permet.", "info",
                     cle=f"stops-manuel-{local:%Y%m%d}")
    elif en_seance and ctx.pf.positions() and (etat.derniere_verif_stops is None
                                             or quand - etat.derniere_verif_stops >= INTERVALLE_STOPS):
        etat.derniere_verif_stops = quand
        try:
            live = client.live()
            if live.seance != local.date():
                raise FormatInattendu(f"séance affichée {live.seance:%d/%m/%Y}")
            for a in verifier_stops(ctx, {t: c.dernier_cours for t, c in live.cours.items()}, quand):
                coord.poster(quand, "🚨 STOP TOUCHÉ", a, "urgent",
                             cle=cle_relance_stop(a, local, regles["tickets"]["relance_stop_minutes"]))
        except (SourceIndisponible, FormatInattendu) as e:
            coord.poster(quand, "🔴 Donnée périmée en séance",
                         f"Impossible de surveiller les stops : {e}. Surveille tes positions toi-même.",
                         "urgent", cle=f"live-{local:%Y%m%d%H}")

    # 4. après la clôture : Scout puis la chaîne du soir (une fois par séance)
    if not jour_seance:
        return
    if etat.derniere_tentative_scout and quand - etat.derniere_tentative_scout < timedelta(minutes=30):
        return
    r = Scout(moteur, regles, cal, client, horloge=lambda: quand).executer()
    if r.statut in {"panne", "partiel"}:
        etat.derniere_tentative_scout = quand
        aide = "" if getattr(client, "temps_reel", True) else \
            " 👉 Exporte les cours du jour et dépose le fichier sur le dashboard (page « Import des cours »)."
        coord.poster(quand, "🔴 Données du jour indisponibles", r.message + aide, "urgent", cle=f"scout-{local:%Y%m%d}")
        return
    if r.statut not in {"termine", "deja_fait", "suspendu"}:
        return
    seance = local.date()
    with moteur.connect() as c:
        if c.execute(select(executions).where(executions.c.agent == "soir", executions.c.seance == seance)).first():
            return
    if mode == "PAPER":
        executer_paper(ctx, seance, quand)
        bas = {}
        with moteur.connect() as c:
            for b in c.execute(select(barres).where(barres.c.seance == seance)).mappings():
                if b["plus_bas"] is not None or b["cloture"] is not None:
                    bas[b["ticker"]] = b["plus_bas"] if b["plus_bas"] is not None else b["cloture"]
        for a in verifier_stops(ctx, bas, quand):
            coord.poster(quand, "🚨 STOP TOUCHÉ (PAPER)", a, "urgent", cle=f"stopp-{a[:40]}-{seance}")
    strat = regles.get("strategie") or {}
    if strat.get("type") == "tendance":
        from .agents.strategie import alertes_risque, est_fin_de_mois, proposer_reequilibrage
        for a in alertes_risque(ctx, quand):
            coord.poster(quand, "⚠️ Alerte de risque (sans vente)", a, "urgent",
                         cle="risque-" + hashlib.sha1(a[:50].encode()).hexdigest()[:10] + f"-{seance}")
        if est_fin_de_mois(cal, seance) and r.statut == "termine":
            proposer_reequilibrage(ctx, seance, quand)
    else:
        propositions_sortie(ctx, seance, quand)
    raison = verifier_limites_pertes(moteur, regles, cal, ctx.pf, quand)
    if raison:
        coord.poster(quand, "🛑 Shield : nouveaux tickets suspendus", f"{raison}. Rien ne repartira sans ton accord "
                     "(bouton « Réactiver » sur la page Shield).", "urgent", cle=f"limite-{seance}")
    if r.statut == "termine" and strat.get("type") != "tendance":
        creer_propositions_achat(ctx, seance, quand)
    coord.resume_soir(seance, quand, r.message)
    coord.demander_accords(quand)
    if seance.weekday() == 4:
        texte = rediger_revue(moteur, cal, ctx.pf, seance - timedelta(days=4), quand, regles.get("regles_validees_par_lab"))
        coord.poster(quand, "📓 Revue de la semaine", texte, "soir", cle=f"revue-{seance}")
    with moteur.begin() as c:
        c.execute(insert(executions).values(agent="soir", seance=seance, termine_le_utc=iso_utc(quand)))
    journaliser(moteur, quand, "coordinateur", "soir", f"Chaîne du soir du {seance:%d/%m/%Y} terminée.")

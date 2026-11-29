"""COORDINATEUR — le seul agent qui me parle (Telegram + dashboard).

- Chaque soir de séance : résumé du marché, des agents, du portefeuille, des blocages
  de Shield, des propositions pour demain et LA décision attendue.
- En séance : seulement l'urgent (stop touché, proposition qui expire, donnée périmée,
  agent silencieux).
- Il route mes réponses (Approuver / Refuser) vers Ticket. Il ne décide jamais seul.
Texte entièrement déterministe (aucune IA ne choisit quoi acheter ou vendre).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from sqlalchemy import insert, select, update
from sqlalchemy.engine import Engine

from ..db import barres, indices, journal, messages, propositions
from ..telegram import Telegram, TelegramIndisponible
from ..temps import iso_utc, vers_casa
from .. import vues
from .ticket import Contexte, decider
from ..marche import DEVISE

NOM = "coordinateur"


class Coordinateur:
    def __init__(self, ctx: Contexte, telegram: Telegram | None = None):
        self.ctx, self.tg = ctx, telegram

    # --- envoi ---------------------------------------------------------------
    def poster(self, quand: datetime, titre: str, texte: str, urgence: str = "info", cle: str | None = None,
               boutons: list[tuple[str, str]] | None = None) -> bool:
        """Enregistre le message (visible sur le dashboard) puis l'envoie sur Telegram.
        Une même `cle` n'est jamais envoyée deux fois."""
        m = self.ctx.moteur
        with m.begin() as c:
            if cle and c.execute(select(messages.c.id).where(messages.c.cle == cle)).first():
                return False
            mid = c.execute(insert(messages).values(horodatage_utc=iso_utc(quand), urgence=urgence, titre=titre,
                                                    texte=texte, envoye_telegram="non", cle=cle)).inserted_primary_key[0]
        if self.tg:
            try:
                ok = self.tg.envoyer(f"{titre}\n\n{texte}", boutons)
            except TelegramIndisponible:
                ok = False
            with m.begin() as c:
                c.execute(update(messages).where(messages.c.id == mid).values(envoye_telegram="oui" if ok else "échec"))
        return True

    # --- réponses Telegram --------------------------------------------------------
    def traiter_reponses(self, quand: datetime) -> list[str]:
        if not self.tg:
            return []
        res = []
        try:
            reponses = self.tg.lire_reponses()
        except TelegramIndisponible:
            return []
        for action, valeur in reponses:
            if action in {"ok", "non"} and valeur.isdigit():
                r = decider(self.ctx, int(valeur), action == "ok", quand, "Telegram")
                res.append(r)
                self.poster(quand, "Réponse enregistrée", r, "info")
        return res

    # --- propositions : demande d'accord ---------------------------------------------
    def demander_accords(self, quand: datetime) -> None:
        with self.ctx.moteur.connect() as c:
            attente = c.execute(select(propositions).where(propositions.c.statut == "EN_ATTENTE")).mappings().all()
        for p in attente:
            exp = vers_casa(datetime.fromisoformat(p["expire_le_utc"]))
            texte = (f"{p['sens']} {p['quantite']} {self.ctx.nom(p['ticker'])} ({p['ticker']}) à {p['prix_limite']:.2f} {DEVISE} "
                     f"(cours limité), séance du {p['seance_visee']:%d/%m/%Y}.\n"
                     + (f"Stop : {p['stop']:.2f} {DEVISE} · Risque : {p['risque_mad']} {DEVISE} ({p['risque_pct']} %) · "
                        f"si gap : {p['risque_gap_mad']} {DEVISE}\n" if p["stop"] else "")
                     + f"Raison : {p['raison']}\nShield : AUTORISÉ.\n"
                     + (f"Stratégie {ctx_strat} : positive en backtest mais NON prouvée (mode PAPER).\n"
                        if (ctx_strat := (self.ctx.regles.get("strategie") or {}).get("active")) and ctx_strat in p["regle"]
                        else "⚠️ Règle NON validée par Lab (mode PAPER, pour observer).\n")
                     + f"Sans réponse, la proposition expire le {exp:%d/%m à %H:%M}.")
            self.poster(quand, f"🟡 Accord demandé — proposition #{p['id']}", texte, "info",
                        cle=f"accord-{p['id']}", boutons=[("✅ Approuver", f"ok:{p['id']}"), ("❌ Refuser", f"non:{p['id']}")])
            if exp - vers_casa(quand) <= timedelta(hours=1):
                self.poster(quand, f"⏰ Proposition #{p['id']} expire bientôt",
                            f"{p['ticker']} : réponds avant {exp:%H:%M}, sinon rien ne sera fait.", "urgent",
                            cle=f"expire-{p['id']}")

    # --- résumé du soir ------------------------------------------------------------------
    def resume_soir(self, seance: date, quand: datetime, scout_message: str) -> str:
        m, ctx = self.ctx.moteur, self.ctx
        with m.connect() as c:
            code = ctx.cal.data.get("indice_reference", "MASI")
            masi = c.execute(select(indices).where(indices.c.code == code).order_by(indices.c.seance.desc()).limit(2)).mappings().all()
            blocs = c.execute(select(journal).where(journal.c.agent == "shield", journal.c.type == "blocage",
                                                    journal.c.horodatage_utc >= iso_utc(quand - timedelta(hours=20)))).mappings().all()
            attente = c.execute(select(propositions).where(propositions.c.statut == "EN_ATTENTE")).mappings().all()
        l = [f"📊 RÉSUMÉ DU {seance:%d/%m/%Y} — MODE {ctx.mode}"]
        if len(masi) == 2:
            l.append(f"Marché : {code} {masi[0]['valeur']:,.2f} ({(masi[0]['valeur'] / masi[1]['valeur'] - 1) * 100:+.2f} %).".replace(",", " "))
        elif masi:
            l.append(f"Marché : {code} {masi[0]['valeur']:,.2f} (variation : historique insuffisant).".replace(",", " "))
        lignes_val = []
        for a in ctx.regles.get("actions_surveillees") or []:
            with m.connect() as c:
                bs = c.execute(select(barres).where(barres.c.ticker == a["ticker"], barres.c.cloture.is_not(None))
                               .order_by(barres.c.seance.desc()).limit(2)).mappings().all()
            if len(bs) == 2 and bs[0]["seance"] == seance:
                lignes_val.append(f"{a['ticker']} {bs[0]['cloture']:g} ({(bs[0]['cloture'] / bs[1]['cloture'] - 1) * 100:+.1f} %)")
        l.append("Mes valeurs : " + (", ".join(lignes_val) or "aucun cours du jour"))
        l.append(f"Scout : {scout_message}")
        etats = vues.etat_agents(m, quand, ctx.regles["surveillance"]["alerte_silence_agent_minutes"])
        l.append("Agents : " + ", ".join(f"{a['agent']} {'🟢' if a['etat'] == 'vert' else '🟠' if a['etat'] == 'orange' else '🔴'}" for a in etats))
        pos = ctx.pf.positions()
        courbe = vues.courbe_valeur(m, ctx.pf.operations(), ctx.cal, seance)
        p = vues.pnl(courbe)
        solde = courbe[-1].valeur if courbe else None
        l.append(f"Portefeuille : solde {solde if solde is not None else 'incalculable'} {DEVISE}, {len(pos)} position(s). "
                 f"Jour {p['jour_net'] if p['jour_net'] is not None else '—'} {DEVISE} net, total {p['total_net'] if p['total_net'] is not None else '—'} {DEVISE} net.")
        l.append(f"Shield a bloqué : {len(blocs)}" + (" — " + " | ".join(b["message"][:90] for b in blocs[:3]) if blocs else ""))
        if attente:
            l.append(f"Propositions pour demain : {len(attente)} (détail et boutons dans les messages suivants).")
            l.append("👉 DÉCISION ATTENDUE : approuver ou refuser chaque proposition avant 9h00.")
        else:
            l.append("Propositions pour demain : aucune.")
            l.append("👉 Aucune décision attendue ce soir.")
        texte = "\n".join(l)
        self.poster(quand, f"Résumé du soir — {seance:%d/%m/%Y}", texte, "soir", cle=f"soir-{seance.isoformat()}")
        return texte

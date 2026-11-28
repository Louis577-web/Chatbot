"""Flux complet signal → proposition → approbation → ticket → exécution, et Shield.
Données FICTIVES de test uniquement."""
from datetime import date, timedelta

import pytest
from sqlalchemy import insert, select

from app.agents.shield import KILL_SWITCH, SUSPENSION, Proposition, controler, ecrire_etat, lire_etat, \
    verifier_limites_pertes
from app.agents.ticket import ConfirmationRefusee, Contexte, confirmer, creer_propositions_achat, decider, \
    executer_paper, expirer, verifier_stops
from app.db import barres, propositions, signaux, tickets
from app.portefeuille import Portefeuille
from app.telegram import Telegram
from tests.conftest import horloge

SEANCE = date(2026, 11, 27)
LUNDI = date(2026, 11, 30)
SOIR = horloge(SEANCE, "16:40")()


def barre(t, d, c, vol=5e6, o=None, h=None, l=None, q=100000):
    return dict(ticker=t, seance=d, ouverture=o or c, plus_haut=h or c, plus_bas=l or c, cloture=c, volume_mad=vol,
                quantite=q, nb_transactions=10, source="test", recupere_le_utc="2026-11-27T16:00:00+00:00")


@pytest.fixture
def ctx(moteur, cal):
    from app.config import charger_regles
    regles = charger_regles()
    pf = Portefeuille(moteur, cal, "PAPER")
    pf.deposer(2000, horloge(date(2026, 11, 2), "09:00")(), "Capital de départ", "test")
    jours = cal.dernieres_seances(SEANCE, 25)
    with moteur.begin() as c:
        c.execute(insert(barres), [barre("ADH", d, 38.0) for d in jours] + [barre("IAM", d, 89.0) for d in jours])
        c.execute(insert(signaux).values(cree_le_utc="2026-11-27T16:31:00+00:00", ticker="ADH",
                                         regle="Clôture au-dessus de la moyenne mobile 20 jours", seance=SEANCE,
                                         seance_visee=LUNDI, cours=38.0, moyenne=37.96, statut="actif",
                                         raison="ADH clôture à 38.00 MAD…", source="test"))
    return Contexte(moteur, regles, cal, pf, "PAPER")


def prop_id(ctx):
    return creer_propositions_achat(ctx, SEANCE, SOIR)[0]


def statut_prop(ctx, pid):
    with ctx.moteur.connect() as c:
        return c.execute(select(propositions.c.statut).where(propositions.c.id == pid)).scalar_one()


def ticket(ctx, tid):
    with ctx.moteur.connect() as c:
        return dict(c.execute(select(tickets).where(tickets.c.id == tid)).mappings().one())


# --- flux nominal ------------------------------------------------------------
def test_flux_complet_jusqu_a_la_position(ctx):
    pid = prop_id(ctx)
    assert statut_prop(ctx, pid) == "EN_ATTENTE"
    with ctx.moteur.connect() as c:
        p = c.execute(select(propositions).where(propositions.c.id == pid)).mappings().one()
    assert p["prix_limite"] == 38.38 and p["stop"] == pytest.approx(35.69, abs=0.01)
    assert p["risque_pct"] <= 1.0                              # 1 % de risque, frais inclus
    assert ctx.pf.positions() == {}                            # rien n'existe sans accord
    msg = decider(ctx, pid, True, horloge(SEANCE, "20:00")(), "test")
    tid = int(msg.split("#")[-1].split()[0])
    t = ticket(ctx, tid)
    assert "PAPER – NE PAS SAISIR" in t["texte"] and "Stop prévu" in t["texte"] and "Raison" in t["texte"]
    assert ctx.pf.positions() == {}                            # ticket non exécuté => pas de position
    with ctx.moteur.begin() as c:
        c.execute(insert(barres).values(**barre("ADH", LUNDI, 38.2, o=38.5, h=38.6, l=38.0)))
    executer_paper(ctx, LUNDI, horloge(LUNDI, "16:40")())
    assert ticket(ctx, tid)["statut"] == "EXECUTE"
    pos = ctx.pf.positions()["ADH"]
    assert pos.quantite == p["quantite"]
    assert ctx.pf.operations()[-1]["prix"] == 38.38            # limite (l'ouverture 38,5 était au-dessus)


def test_refus_ne_cree_rien(ctx):
    pid = prop_id(ctx)
    decider(ctx, pid, False, horloge(SEANCE, "20:00")(), "test")
    assert statut_prop(ctx, pid) == "REFUSEE"
    with ctx.moteur.connect() as c:
        assert c.execute(select(tickets)).first() is None


def test_proposition_expire_a_9h(ctx):
    pid = prop_id(ctx)
    expirer(ctx, horloge(LUNDI, "09:00")())
    assert statut_prop(ctx, pid) == "EXPIREE"
    assert "déjà EXPIREE" in decider(ctx, pid, True, horloge(LUNDI, "09:05")(), "test")


def test_approbation_trop_tardive(ctx):
    pid = prop_id(ctx)
    assert "EXPIRÉE" in decider(ctx, pid, True, horloge(LUNDI, "09:30")(), "test")


def test_deux_fois_la_meme_proposition_pas_de_doublon(ctx):
    assert prop_id(ctx) == prop_id(ctx)


def test_ticket_jamais_confirme_la_position_n_existe_pas(ctx):
    pid = prop_id(ctx)
    decider(ctx, pid, True, horloge(SEANCE, "20:00")(), "test")
    assert ctx.pf.positions() == {} and ctx.pf.cash_total() == 2000


def test_limite_non_atteinte_non_execute(ctx):
    pid = prop_id(ctx)
    tid = int(decider(ctx, pid, True, horloge(SEANCE, "20:00")(), "test").split("#")[-1].split()[0])
    with ctx.moteur.begin() as c:
        c.execute(insert(barres).values(**barre("ADH", LUNDI, 40.0, o=39.5, h=40.5, l=39.0)))
    executer_paper(ctx, LUNDI, horloge(LUNDI, "16:40")())
    assert ticket(ctx, tid)["statut"] == "NON_EXECUTE" and ctx.pf.positions() == {}


def test_execution_partielle(ctx):
    pid = prop_id(ctx)
    tid = int(decider(ctx, pid, True, horloge(SEANCE, "20:00")(), "test").split("#")[-1].split()[0])
    with ctx.moteur.begin() as c:
        c.execute(insert(barres).values(**barre("ADH", LUNDI, 38.0, q=2)))   # seulement 2 titres échangés
    executer_paper(ctx, LUNDI, horloge(LUNDI, "16:40")())
    assert ticket(ctx, tid)["statut"] == "PARTIEL" and ctx.pf.positions()["ADH"].quantite == 2


# --- confirmations manuelles (mode RÉEL) : fautes de frappe -----------------------
@pytest.mark.parametrize("statut,q,prix,attendu", [
    ("EXECUTE", "TOTAL", 3838.0, "au-dessus de ta limite"),    # prix x100
    ("EXECUTE", "TOTAL", 3.838, "aberrant"),                   # prix /10
    ("EXECUTE", 999, 38.38, "impossible"),                     # quantité tapée en trop
    ("EXECUTE", 1, 38.38, "Partiellement"),
    ("PARTIEL", 0, 38.38, "impossible"),
])
def test_confirmation_avec_faute_de_frappe_refusee(ctx, statut, q, prix, attendu):
    pid = prop_id(ctx)
    tid = int(decider(ctx, pid, True, horloge(SEANCE, "20:00")(), "test").split("#")[-1].split()[0])
    if q == "TOTAL":
        q = ticket(ctx, tid)["quantite"]
    with pytest.raises(ConfirmationRefusee, match=attendu):
        confirmer(ctx, tid, statut, q, prix, None, horloge(LUNDI, "10:00")(), "confirmation manuelle")
    assert ctx.pf.positions() == {}


def test_confirmation_deux_fois_refusee(ctx):
    pid = prop_id(ctx)
    tid = int(decider(ctx, pid, True, horloge(SEANCE, "20:00")(), "test").split("#")[-1].split()[0])
    confirmer(ctx, tid, "NON_EXECUTE", 0, None, None, horloge(LUNDI, "16:00")(), "manuel")
    with pytest.raises(ConfirmationRefusee, match="déjà"):
        confirmer(ctx, tid, "EXECUTE", ticket(ctx, tid)["quantite"], 38.38, None, horloge(LUNDI, "16:05")(), "manuel")


# --- Shield -------------------------------------------------------------------------
def p(**k):
    base = dict(ticker="ADH", sens="ACHAT", quantite=5, prix_limite=38.38, stop=35.69, seance_visee=LUNDI, regle="r")
    base.update(k)
    return Proposition(**base)


def bloque(ctx, prop, mode="PAPER"):
    v = controler(ctx.moteur, ctx.regles, ctx.cal, ctx.pf, prop, SOIR, mode)
    return v.ok, " | ".join(v.raisons_blocage)


def test_shield_autorise_une_proposition_correcte(ctx):
    assert bloque(ctx, p())[0] is True


@pytest.mark.parametrize("modif,motif", [
    (dict(stop=None), "Stop présent"),
    (dict(quantite=50), "Risque par trade"),
    (dict(seance_visee=date(2026, 11, 28)), "Séance"),          # samedi
    (dict(seance_visee=date(2026, 12, 1)), "Séance"),           # pas la séance suivante
    (dict(prix_limite=60.0, stop=55.0, quantite=1), "Prix cohérent"),
    (dict(ticker="ZZZ"), "Valeur autorisée"),
    (dict(instrument="future"), "Instrument"),
    (dict(instrument="opcvm"), "Instrument"),
    (dict(bourse="BRVM"), "Instrument"),
    (dict(sens="VENTE"), "Vente de titres détenus"),
    (dict(quantite=2.5), "Quantité"),
])
def test_shield_bloque(ctx, modif, motif):
    ok, raisons = bloque(ctx, p(**modif))
    assert not ok and motif in raisons


def test_shield_bloque_achat_au_dela_du_cash(ctx):
    ctx.regles["risque"]["risque_par_trade_pct"] = 100       # on enlève la limite de risque pour isoler le cash
    ctx.regles["limites_shield"]["exposition_max_par_valeur_pct"] = 1000
    ctx.regles["limites_shield"]["exposition_max_par_secteur_pct"] = 1000
    ok, raisons = bloque(ctx, p(quantite=60))
    assert not ok and "Cash disponible" in raisons


def test_shield_bloque_exposition_valeur(ctx):
    ctx.regles["risque"]["risque_par_trade_pct"] = 100
    ok, raisons = bloque(ctx, p(quantite=15, stop=38.0))       # 575 MAD > 20 % de 2000
    assert not ok and "Exposition par valeur" in raisons


def test_shield_bloque_donnee_perimee(ctx, moteur):
    ok, raisons = bloque(ctx, p(ticker="IAM", prix_limite=89.5, stop=88.0, quantite=1,
                                seance_visee=date(2026, 12, 2)))
    assert not ok


def test_shield_bloque_liquidite(ctx, moteur):
    with moteur.begin() as c:
        c.execute(barres.delete().where(barres.c.ticker == "ADH"))
        c.execute(insert(barres), [barre("ADH", d, 38.0, vol=500.0) for d in ctx.cal.dernieres_seances(SEANCE, 25)])
    ok, raisons = bloque(ctx, p())
    assert not ok and "Liquidité" in raisons


def test_shield_mode_reel_regle_non_validee(ctx):
    ok, raisons = bloque(ctx, p(), mode="REEL")
    assert not ok and "NON validée" in raisons


def test_kill_switch_bloque_tout_et_ne_repart_pas_seul(ctx):
    ecrire_etat(ctx.moteur, KILL_SWITCH, True, "test", SOIR, "moi")
    ok, raisons = bloque(ctx, p())
    assert not ok and "ARRÊT D'URGENCE" in raisons
    assert lire_etat(ctx.moteur, KILL_SWITCH) is not None       # toujours actif tant que je ne le coupe pas
    ecrire_etat(ctx.moteur, KILL_SWITCH, False, "reprise", SOIR, "moi")
    assert bloque(ctx, p())[0] is True


def test_trois_pertes_consecutives_suspendent(ctx):
    for i in range(3):
        j = date(2026, 11, 3 + i)
        ctx.pf.acheter("ADH", 2, 38.0, 1.0, horloge(j, "10:00")(), "t", "t")
        ctx.pf.vendre("ADH", 2, 37.0, 1.0, 0, horloge(j, "14:00")(), "t", "t")
    raison = verifier_limites_pertes(ctx.moteur, ctx.regles, ctx.cal, ctx.pf, SOIR)
    assert "3 pertes consécutives" in raison and lire_etat(ctx.moteur, SUSPENSION)
    assert not bloque(ctx, p())[0]


def test_perte_du_jour_de_3_pct_suspend(ctx, moteur):
    ctx.pf.acheter("IAM", 4, 89.0, 1.0, horloge(date(2026, 11, 25), "10:00")(), "t", "t")
    with moteur.begin() as c:
        c.execute(barres.update().where(barres.c.ticker == "IAM", barres.c.seance == SEANCE).values(cloture=70.0))
    assert "perte du jour" in verifier_limites_pertes(ctx.moteur, ctx.regles, ctx.cal, ctx.pf, SOIR)


# --- stops ---------------------------------------------------------------------------
def test_stop_touche_ticket_de_vente_pret_sans_doublon(ctx):
    pid = prop_id(ctx)
    tid = int(decider(ctx, pid, True, horloge(SEANCE, "20:00")(), "test").split("#")[-1].split()[0])
    with ctx.moteur.begin() as c:
        c.execute(insert(barres).values(**barre("ADH", LUNDI, 38.0)))
    executer_paper(ctx, LUNDI, horloge(LUNDI, "16:40")())
    a1 = verifier_stops(ctx, {"ADH": 35.0}, horloge(date(2026, 12, 1), "11:00")())
    a2 = verifier_stops(ctx, {"ADH": 34.8}, horloge(date(2026, 12, 1), "11:15")())   # relance
    assert "STOP TOUCHÉ" in a1[0] and "Ticket de vente" in a1[0]
    assert "STOP TOUCHÉ" in a2[0] and "Ticket de vente" not in a2[0]               # pas de 2e ticket
    with ctx.moteur.connect() as c:
        ventes = c.execute(select(tickets).where(tickets.c.sens == "VENTE")).all()
    assert len(ventes) == 1


# --- Telegram ---------------------------------------------------------------------------
def test_telegram_ignore_les_inconnus():
    envoyes = []

    def transport(methode, donnees):
        envoyes.append(methode)
        if methode == "getUpdates":
            return {"ok": True, "result": [
                {"update_id": 1, "callback_query": {"id": "a", "data": "ok:7", "from": {"id": 999},
                                                     "message": {"chat": {"id": 999}}}},
                {"update_id": 2, "callback_query": {"id": "b", "data": "non:8", "from": {"id": 42},
                                                     "message": {"chat": {"id": 42}}}}]}
        return {"ok": True}
    tg = Telegram("42", transport)
    assert tg.lire_reponses() == [("non", "8")]

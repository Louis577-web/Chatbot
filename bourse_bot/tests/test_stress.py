"""Phase 4 — stress tests des pannes courantes (complément des tests existants).
Chaque test porte le numéro du scénario du rapport Phase 4. Données FICTIVES."""
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import insert, select

from app.agents.shield import Proposition, controler
from app.agents.ticket import Contexte, creer_propositions_achat, decider, executer_paper, plans_positions, \
    verifier_stops
from app.calendrier import Calendrier
from app.config import charger_calendrier
from app.db import barres, journal, tickets
from app.orchestre import cle_relance_stop
from app.portefeuille import Portefeuille
from app.releves import ImportIllisible, lire_avis, lire_releve, rapprocher
from app.temps import vers_casa
from tests.conftest import horloge
from tests.test_flux_complet import LUNDI, SEANCE, SOIR, barre, ctx, prop_id, ticket  # noqa: F401


def approuver(ctx):
    pid = prop_id(ctx)
    return int(decider(ctx, pid, True, horloge(SEANCE, "20:00")(), "test").split("#")[-1].split()[0])


# S01 — ticket en double
def test_s01_ticket_en_double_bloque(ctx):
    approuver(ctx)
    v = controler(ctx.moteur, ctx.regles, ctx.cal, ctx.pf,
                  Proposition("ADH", "ACHAT", 3, 38.38, 35.69, LUNDI, "autre règle"), SOIR)
    assert not v.ok and any("Pas de doublon" in r for r in v.raisons_blocage)


# S02 — stop touché sans réaction : relances toutes les 30 minutes, sans 2e ticket
def test_s02_relances_stop(ctx):
    approuver(ctx)
    with ctx.moteur.begin() as c:
        c.execute(insert(barres).values(**barre("ADH", LUNDI, 38.0)))
    executer_paper(ctx, LUNDI, horloge(LUNDI, "16:40")())
    t1, t2, t3 = (horloge(date(2026, 12, 1), h)() for h in ("10:00", "10:15", "10:31"))
    a1 = verifier_stops(ctx, {"ADH": 35.0}, t1)[0]
    a3 = verifier_stops(ctx, {"ADH": 35.0}, t3)[0]
    k = lambda a, t: cle_relance_stop(a, vers_casa(t), 30)
    assert k(a3, t1) == k(a3, t2)                     # pas de spam dans la même demi-heure
    assert k(a3, t1) != k(a3, t3)                     # mais une RELANCE la demi-heure suivante
    with ctx.moteur.connect() as c:
        assert len(c.execute(select(tickets).where(tickets.c.sens == "VENTE")).all()) == 1


# S03 — mauvaise taille de position
def test_s03_taille_excessive_bloquee(ctx):
    v = controler(ctx.moteur, ctx.regles, ctx.cal, ctx.pf,
                  Proposition("ADH", "ACHAT", 40, 38.38, 35.69, LUNDI, "r"), SOIR)
    assert not v.ok and any("Risque par trade" in r for r in v.raisons_blocage)


# S10 — séance aménagée du Ramadan
def test_s10_horaires_ramadan(cal):
    data = charger_calendrier()
    data["horaires_ramadan"]["periodes"] = [{"debut": date(2026, 2, 18), "fin": date(2026, 3, 19), "verifie": True,
                                             "pre_negociation": "08:10-09:00", "fixing_ouverture": "09:00-09:30",
                                             "continu": "09:30-13:20", "fixing_cloture": "13:20-13:30"}]
    c = Calendrier(data)
    assert c.horaires_du_jour(date(2026, 3, 2))["cloture"] == "13:30"
    assert c.horaires_du_jour(date(2026, 3, 2))["ramadan"] is True
    assert c.horaires_du_jour(date(2026, 4, 2))["cloture"] == "15:30"


def test_s10_ramadan_sans_horaires_saisis_alerte(cal):
    assert cal.ramadan_sans_horaires(date(2026, 3, 2))          # ~18 jours avant l'Aïd Al Fitr estimé
    assert not cal.ramadan_sans_horaires(date(2026, 4, 2))


# S14 — avis d'opéré ou relevé illisible : refus explicite, jamais de devinette
@pytest.mark.parametrize("contenu,motif", [
    (b"%PDF-1.7 ....", "ne devine pas"),
    (b"n'importe quoi", "En-t"),
    (b"date;element;ticker;quantite;montant_mad\n30/11/2026;ESPECES;;;1729\n", "date illisible"),
    (b"date;element;ticker;quantite;montant_mad\n2026-11-30;ESPECES;;;mille\n", "pas un nombre"),
    (b"date;element;ticker;quantite;montant_mad\n2026-11-30;TITRE;IAM;2,5;\n2026-11-30;ESPECES;;;10\n", "invalide"),
])
def test_s14_document_illisible(contenu, motif):
    with pytest.raises(ImportIllisible, match=motif):
        lire_releve(contenu)


def test_s14_avis_lisible_et_illisible():
    ok = lire_avis(b"date;sens;ticker;quantite;prix;frais;impots\n2026-11-30;ACHAT;IAM;3;89,00;2,70;0\n")
    assert ok[0].prix == 89.0 and ok[0].quantite == 3
    with pytest.raises(ImportIllisible):
        lire_avis(b"date;sens;ticker;quantite;prix;frais;impots\n2026-11-30;ACHETER;IAM;3;89;2;0\n")


# S15 — redémarrage du bot avec des positions ouvertes : rien n'est perdu
def test_s15_redemarrage_avec_positions(ctx, cal):
    approuver(ctx)
    with ctx.moteur.begin() as c:
        c.execute(insert(barres).values(**barre("ADH", LUNDI, 38.0)))
    executer_paper(ctx, LUNDI, horloge(LUNDI, "16:40")())
    neuf = Contexte(ctx.moteur, ctx.regles, Calendrier(charger_calendrier()), Portefeuille(ctx.moteur, cal, "PAPER"))
    assert neuf.pf.positions()["ADH"].quantite == ctx.pf.positions()["ADH"].quantite
    assert plans_positions(neuf)["ADH"]["stop"] == pytest.approx(35.69, abs=0.01)


# S16 — alerte webhook rejouée : il n'existe AUCUN point d'entrée webhook (option gratuite sans TradingView)
def test_s16_aucun_webhook(moteur, cal, regles):
    from fastapi.testclient import TestClient
    from app.web.main import create_app
    from tests.test_dashboard import AUTH, MAINTENANT
    c = TestClient(create_app(moteur, cal, AUTH, horloge=MAINTENANT, regles_loader=lambda: regles))
    for url in ("/webhook", "/webhook/tradingview", "/api/webhook"):
        assert c.post(url, json={"secret": "x"}).status_code in (404, 405)


# S21 — dividende / augmentation de capital : les cours ajustés sont RAFRAÎCHIS, pas figés
def test_s21_cours_ajustes_rafraichis(moteur, regles, cal):
    from app.agents.scout import Scout
    from app.data.bvc import Barre
    s = Scout(moteur, regles, cal, None)
    j = date(2026, 11, 2)
    s._enregistrer_barres([Barre("IAM", j, 100, 100, 100, 100.0, 1e6, 1, 1)], SOIR)
    s._enregistrer_barres([Barre("IAM", j, 95, 95, 95, 95.0, 1e6, 1, 1)], SOIR)   # ajusté d'un dividende de 5
    with moteur.connect() as c:
        assert c.execute(select(barres.c.cloture).where(barres.c.ticker == "IAM")).scalar_one() == 95.0


# S22 — ticket « réel » alors que MODE_REEL=false (ou sans « go live »)
@pytest.mark.parametrize("env", [None, "false", "true"])
def test_s22_jamais_de_ticket_reel_sans_double_verrou(ctx, monkeypatch, env):
    from app.mode import mode_courant
    if env is None:
        monkeypatch.delenv("MODE_REEL", raising=False)
    else:
        monkeypatch.setenv("MODE_REEL", env)
    import os
    assert mode_courant(os.environ.get("MODE_REEL"), None) == "PAPER"   # la phrase n'est jamais fournie au worker
    tid = approuver(ctx)
    t = ticket(ctx, tid)
    assert t["mode"] == "PAPER" and t["texte"].startswith("⚠️ PAPER – NE PAS SAISIR")


# S23 — solde ou historique différent des relevés
def test_s23_ecart_avec_releve(ctx):
    ok = rapprocher(ctx.moteur, ctx.pf, lire_releve(
        b"date;element;ticker;quantite;montant_mad\n2026-11-30;ESPECES;;;2000,00\n"), "releve.csv", SOIR)
    assert ok["resultat"] == "ok"
    ko = rapprocher(ctx.moteur, ctx.pf, lire_releve(
        b"date;element;ticker;quantite;montant_mad\n2026-11-30;ESPECES;;;1990,00\n2026-11-30;TITRE;IAM;3;\n"),
        "releve.csv", SOIR)
    assert ko["resultat"] == "ecart" and len(ko["ecarts"]) == 2
    with ctx.moteur.connect() as c:
        assert c.execute(select(journal).where(journal.c.type == "ecart_releve")).first()

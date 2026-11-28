import csv
import io
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert

from app import vues
from app.db import barres, battre, indices
from app.portefeuille import Portefeuille
from app.web.main import create_app
from app.web.securite import ConfigAuth, ConfigurationManquante
from tests.conftest import horloge

MDP = "un-mot-de-passe-solide"
AUTH = ConfigAuth("louis", MDP, "x" * 40, cookie_securise=False)
MAINTENANT = horloge(date(2026, 11, 27), "18:00")


def barre(ticker, jour, cloture):
    return dict(ticker=ticker, seance=jour, ouverture=cloture, plus_haut=cloture, plus_bas=cloture, cloture=cloture,
                volume_mad=1e6, quantite=1, nb_transactions=1, source="test", recupere_le_utc="2026-11-27T16:00:00+00:00")


@pytest.fixture
def pf(moteur, cal):
    p = Portefeuille(moteur, cal, "PAPER")
    p.deposer(2000, horloge(date(2026, 11, 23), "09:00")(), "Capital de départ", "test")
    return p


@pytest.fixture
def client(moteur, cal, regles, pf):
    app = create_app(moteur, cal, AUTH, horloge=MAINTENANT, regles_loader=lambda: regles)
    return TestClient(app)


def se_connecter(client, mdp=MDP):
    return client.post("/connexion", data={"utilisateur": "louis", "mot_de_passe": mdp}, follow_redirects=False)


# --- sécurité --------------------------------------------------------------
@pytest.mark.parametrize("url", ["/", "/operations", "/operations.csv", "/operations.xlsx", "/journal", "/signaux"])
def test_toutes_les_pages_exigent_la_connexion(client, url):
    r = client.get(url, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/connexion"


def test_mauvais_mot_de_passe_refuse(client):
    assert se_connecter(client, "faux").status_code == 401
    assert client.get("/", follow_redirects=False).status_code == 303


def test_blocage_apres_5_essais(client):
    for _ in range(5):
        se_connecter(client, "faux")
    assert se_connecter(client).status_code == 429          # même le bon mot de passe est bloqué


def test_mot_de_passe_trop_court_refuse():
    with pytest.raises(ConfigurationManquante):
        ConfigAuth("u", "court", "x" * 40).verifier()


def test_entetes_de_securite(client):
    r = client.get("/connexion")
    assert r.headers["X-Frame-Options"] == "DENY" and "default-src 'self'" in r.headers["Content-Security-Policy"]


def test_sante_ne_revele_rien(client):
    assert client.get("/sante").json() == {"ok": True}


# --- vue d'ensemble ----------------------------------------------------------
def test_vue_ensemble_solde_et_mode_paper(client):
    se_connecter(client)
    html = client.get("/").text
    assert "SOLDE TOTAL" in html and "2 000,00 MAD" in html
    assert "MODE PAPER" in html
    assert "DÉMO" not in html and "exemple" not in html.lower()


def test_solde_inclut_les_actions_au_dernier_cours(client, moteur, pf):
    pf.acheter("IAM", 3, 89.0, 4.0, horloge(date(2026, 11, 24), "11:00")(), "test", "test")
    with moteur.begin() as c:
        c.execute(insert(barres), [barre("IAM", date(2026, 11, 26), 89.0), barre("IAM", date(2026, 11, 27), 95.0)])
    se_connecter(client)
    html = client.get("/").text
    assert "2 014,00 MAD" in html                              # 1729 cash + 3 × 95


def test_solde_incalculable_si_cours_manquant(client, pf):
    pf.acheter("IAM", 3, 89.0, 4.0, horloge(date(2026, 11, 24), "11:00")(), "test", "test")
    se_connecter(client)
    assert "Incalculable" in client.get("/").text


def test_agent_silencieux_passe_au_rouge(moteur):
    battre(moteur, datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc), "scout", "vert", "ok")
    etats = {a["agent"]: a for a in vues.etat_agents(moteur, datetime(2026, 11, 27, 10, 30, tzinfo=timezone.utc), 10)}
    assert etats["scout"]["etat"] == "rouge" and "SILENCIEUX" in etats["scout"]["message"]
    assert etats["worker"]["etat"] == "rouge"                  # jamais démarré


# --- calculs ---------------------------------------------------------------------
def test_pnl_brut_et_net_et_drawdown(moteur, cal, pf):
    pf.acheter("IAM", 10, 100.0, 10.0, horloge(date(2026, 11, 24), "11:00")(), "test", "test")
    with moteur.begin() as c:
        c.execute(insert(barres), [barre("IAM", date(2026, 11, 24), 100.0), barre("IAM", date(2026, 11, 25), 90.0),
                                   barre("IAM", date(2026, 11, 26), 95.0), barre("IAM", date(2026, 11, 27), 110.0)])
    courbe = vues.courbe_valeur(moteur, pf.operations(), cal, date(2026, 11, 27))
    p = vues.pnl(courbe)
    assert p["total_net"] == 90.0            # 990 cash + 1100 actions - 2000 apportés
    assert p["total_brut"] == 100.0          # avant les 10 MAD de frais
    assert p["jour_net"] == 150.0            # 95 -> 110 sur 10 actions
    dd = vues.drawdown([pt.valeur for pt in courbe])
    assert dd["max_pct"] == 5.5 and dd["actuel_pct"] == 0     # sommet 2000 (dépôt) -> creux 1890


def test_gain_realise_sur_vente(moteur, cal, pf):
    pf.acheter("IAM", 10, 100.0, 10.0, horloge(date(2026, 11, 23), "11:00")(), "test", "test")
    pf.vendre("IAM", 4, 120.0, 5.0, 0.0, horloge(date(2026, 11, 24), "11:00")(), "test", "test")
    ventes = [o for o in vues.operations_enrichies(pf.operations()) if o["type"] == "VENTE"]
    assert ventes[0]["pnl_realise"] == pytest.approx(475 - 404)   # 475 nets - 4/10 de 1010
    assert ventes[0]["solde_apres"] == pytest.approx(2000 - 1010 + 475)


def test_comparaison_masi(moteur):
    assert vues.comparaison_masi(moteur, date(2026, 11, 23))["disponible"] is False
    with moteur.begin() as c:
        c.execute(insert(indices), [dict(code="MASI", seance=date(2026, 11, d), valeur=v, source="test",
                                         recupere_le_utc="x") for d, v in [(24, 18000.0), (27, 18180.0)]])
    assert vues.comparaison_masi(moteur, date(2026, 11, 23))["variation_pct"] == 1.0


# --- historique et exports ----------------------------------------------------
def test_historique_plus_recent_en_premier_filtres_et_totaux(client, pf):
    pf.acheter("IAM", 3, 89.0, 4.0, horloge(date(2026, 11, 24), "11:00")(), "achat test", "test")
    se_connecter(client)
    html = client.get("/operations").text
    assert html.index("ACHAT") < html.index("DEPOT")
    assert "TOTAL (2 lignes)" in html
    assert "TOTAL (1 lignes)" in client.get("/operations?type=ACHAT").text
    assert "TOTAL (0 lignes)" in client.get("/operations?q=introuvable").text


def test_export_csv_et_excel(client, pf):
    pf.acheter("IAM", 3, 89.0, 4.0, horloge(date(2026, 11, 24), "11:00")(), "achat test", "test")
    se_connecter(client)
    r = client.get("/operations.csv")
    lignes = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig")), delimiter=";"))
    assert lignes[0][0].startswith("MODE PAPER")
    assert lignes[2][3] == "ACHAT" and lignes[-1][0] == "TOTAL"
    x = client.get("/operations.xlsx")
    assert x.status_code == 200 and x.content[:2] == b"PK"


def test_journal_et_signaux_s_affichent(client, moteur):
    se_connecter(client)
    assert "Connexion réussie" in client.get("/journal").text
    assert "Aucun signal" in client.get("/signaux").text


def test_page_backtests_sans_resultat(client):
    se_connecter(client)
    assert "Aucun backtest" in client.get("/backtests").text


@pytest.mark.parametrize("url", ["/approbations", "/positions", "/shield", "/reglages"])
def test_nouvelles_pages_protegees_et_affichees(client, url):
    assert client.get(url, follow_redirects=False).status_code == 303
    se_connecter(client)
    assert client.get(url).status_code == 200


def test_kill_switch_exige_confirmation_ecrite(client, moteur):
    from app.agents.shield import KILL_SWITCH, lire_etat
    se_connecter(client)
    html = client.get("/shield").text
    import re
    jeton = re.search(r'name="csrf" value="([^"]+)"', html).group(1)
    client.post("/shield/kill", data={"action": "arreter", "confirmation": "oui", "csrf": jeton})
    assert lire_etat(moteur, KILL_SWITCH) is None
    client.post("/shield/kill", data={"action": "arreter", "confirmation": "ARRET", "csrf": "faux"})
    assert lire_etat(moteur, KILL_SWITCH) is None                  # jeton invalide : refusé
    client.post("/shield/kill", data={"action": "arreter", "confirmation": "ARRET", "csrf": jeton})
    assert lire_etat(moteur, KILL_SWITCH) is not None
    assert "ARRÊT D'URGENCE ACTIF" in client.get("/shield").text


def test_reglages_apercu_puis_confirmation_journalisee(client, moteur, tmp_path, monkeypatch):
    import re
    import app.config as config
    import app.web.main as webmain
    fichier = tmp_path / "regles.yaml"
    fichier.write_text(config.CHEMIN_REGLES.read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(config, "CHEMIN_REGLES", fichier)
    se_connecter(client)
    # l'application a capturé le chemin à sa création : on la recrée avec le chemin temporaire
    from app.web.main import create_app
    from fastapi.testclient import TestClient
    from app.calendrier import Calendrier
    from app.config import charger_calendrier, charger_regles
    c2 = TestClient(create_app(moteur, Calendrier(charger_calendrier()), AUTH, horloge=MAINTENANT,
                               regles_loader=charger_regles))
    se_connecter(c2)
    jeton = re.search(r'name="csrf" value="([^"]+)"', c2.get("/reglages").text).group(1)
    nouveau = fichier.read_text(encoding="utf-8").replace("risque_par_trade_pct: 1.0", "risque_par_trade_pct: 0.5")
    r = c2.post("/reglages/apercu", data={"contenu": nouveau, "csrf": jeton})
    assert "risque_par_trade_pct: 0.5" in r.text and "Confirmer" in r.text
    assert "risque_par_trade_pct: 1.0" in fichier.read_text(encoding="utf-8")     # rien d'écrit avant confirmation
    c2.post("/reglages/confirmer", data={"csrf": jeton})
    assert "risque_par_trade_pct: 0.5" in fichier.read_text(encoding="utf-8")
    assert "Règles modifiées" in c2.get("/journal").text
    casse = nouveau.replace("depart_mad: 2000", "")
    r = c2.post("/reglages/apercu", data={"contenu": casse, "csrf": jeton})
    assert "Fichier refusé" in r.text


def test_import_releve_pdf_refuse_puis_csv_avec_ecart_en_rouge(client):
    import re
    se_connecter(client)
    jeton = re.search(r'name="csrf" value="([^"]+)"', client.get("/releves").text).group(1)
    r = client.post("/releves/apercu", data={"csrf": jeton}, files={"fichier": ("avis.pdf", b"%PDF-1.4 xx", "application/pdf")})
    assert "Refusé" in r.text and "ne devine pas" in r.text
    csv_ = b"date;element;ticker;quantite;montant_mad\n2026-11-30;ESPECES;;;1500,00\n"
    r = client.post("/releves/apercu", data={"csrf": jeton}, files={"fichier": ("r.csv", csv_, "text/csv")})
    assert "Aperçu avant validation" in r.text
    client.post("/releves/confirmer", data={"csrf": jeton})
    assert "ÉCART avec le relevé" in client.get("/").text

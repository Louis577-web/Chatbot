from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from app.agents.lab_run import executer_lab_local
from app.agents.scout import Scout
from app.agents.shield import Proposition, controler
from app.agents.ticket import Contexte, creer_propositions_achat
from app.data.base_locale import ClientBaseLocale
from app.data.import_cours import ImportRefuse, enregistrer, lire, sauts_suspects
from app.db import barres, indices, journal
from app.marche import DEVISE, MARCHE
from app.portefeuille import Portefeuille
from tests_brvm.conftest import JOUR, csv_fictif

SOIR = datetime(2026, 11, 27, 16, 0, tzinfo=timezone.utc)      # après la clôture BRVM (15h00 UTC)


def importer(moteur, cal, **k):
    ap = lire(csv_fictif(cal, **k), cal.seuil_variation_pct)
    enregistrer(moteur, ap, "test (données fictives)", SOIR)
    return ap


def test_marche_actif_brvm():
    assert MARCHE == "BRVM" and DEVISE == "FCFA"


def test_regles_du_marche(cal):
    assert cal.seuil_variation_pct == 7.5 and cal.delai_reglement == 2 and cal.decimales_prix == 0
    assert str(cal.tz) == "Africa/Abidjan" and cal.horaires_du_jour(JOUR)["cloture"] == "15:00"
    assert cal.statut(date(2026, 8, 7)) == "ferie"                # fête de l'Indépendance de Côte d'Ivoire


# --- import -----------------------------------------------------------------------
def test_import_valide_cours_et_indice(moteur, cal):
    ap = importer(moteur, cal)
    assert ap.tickers == ["AAAA", "BBBB"] and len(ap.indices) == 80 and not ap.alertes
    with moteur.connect() as c:
        assert c.execute(select(indices.c.code).distinct()).scalars().all() == ["BRVMC"]
        src = c.execute(select(barres.c.source).limit(1)).scalar()
    assert "test" in src
    with moteur.connect() as c:
        assert c.execute(select(journal).where(journal.c.type == "import_cours")).first()


@pytest.mark.parametrize("contenu,motif", [
    (b"%PDF-1.4", "PDF"),
    (b"PK\x03\x04xx", "Excel"),
    (b"Date,Symbole,Cours\n", "En-t"),
    (b"date;ticker;ouverture;plus_haut;plus_bas;cloture;volume_titres\n2026-11-27;AAAA;;;;1.234,5;10\n", "ambigu"),
    (b"date;ticker;ouverture;plus_haut;plus_bas;cloture;volume_titres\n2026-11-27;AAAA;10;12;9;15;10\n", "hors de"),
    (b"date;ticker;ouverture;plus_haut;plus_bas;cloture;volume_titres\n2026-11-27;AAAA;;;;10;1\n2026-11-27;AAAA;;;;11;1\n", "deux fois"),
    (b"date;ticker;ouverture;plus_haut;plus_bas;cloture;volume_titres\n27-11-2026;AAAA;;;;10;1\n", "date illisible"),
    (b"date;ticker;ouverture;plus_haut;plus_bas;cloture;volume_titres\n2026-11-27;AAAA;;;;-5;1\n", "impossible"),
])
def test_import_refuse_sans_deviner(cal, contenu, motif):
    with pytest.raises(ImportRefuse, match=motif):
        lire(contenu, cal.seuil_variation_pct)


def test_saut_impossible_signale(cal):
    ap = lire(csv_fictif(cal, saut=True), cal.seuil_variation_pct)
    assert ap.alertes and "AAAA" in ap.alertes[0] and "non ajusté" in ap.alertes[0]


# --- Scout sur les cours importés ---------------------------------------------------
def test_scout_sur_import(moteur, cal, regles):
    importer(moteur, cal)
    r = Scout(moteur, regles, cal, ClientBaseLocale(moteur), horloge=lambda: SOIR).executer()
    assert r.statut == "termine"
    assert {s["ticker"] for s in r.signaux} == {"AAAA"}
    s = r.signaux[0]
    assert s["seance_visee"] == date(2026, 11, 30) and "FCFA" in s["raison"]


def test_scout_sans_import_du_jour_donnee_perimee(moteur, cal, regles):
    importer(moteur, cal, jour=date(2026, 11, 26))
    r = Scout(moteur, regles, cal, ClientBaseLocale(moteur), horloge=lambda: SOIR).executer()
    assert r.statut == "panne" and "périmée" in r.message


def test_scout_avant_cloture_brvm_attend(moteur, cal, regles):
    importer(moteur, cal)
    r = Scout(moteur, regles, cal, ClientBaseLocale(moteur),
              horloge=lambda: datetime(2026, 11, 27, 14, 30, tzinfo=timezone.utc)).executer()
    assert r.statut == "trop_tot"


# --- Shield, Ticket, portefeuille avec les règles BRVM -----------------------------------
def test_proposition_prix_entiers_en_fcfa_et_risque(moteur, cal, regles):
    importer(moteur, cal)
    Scout(moteur, regles, cal, ClientBaseLocale(moteur), horloge=lambda: SOIR).executer()
    pf = Portefeuille(moteur, cal, "PAPER")
    pf.deposer(120000, SOIR, "Capital de départ", "test")
    ctx = Contexte(moteur, regles, cal, pf, "PAPER")
    from app.db import propositions
    creer_propositions_achat(ctx, JOUR, SOIR)
    with moteur.connect() as c:
        p = c.execute(select(propositions)).mappings().one()
    assert p["prix_limite"] == int(p["prix_limite"]) and p["stop"] == int(p["stop"])
    assert p["statut"] == "EN_ATTENTE" and p["risque_pct"] <= 1.0


def test_shield_seuil_brvm_7_5(moteur, cal, regles):
    importer(moteur, cal)
    pf = Portefeuille(moteur, cal, "PAPER")
    pf.deposer(120000, SOIR, "Capital", "test")
    with moteur.connect() as c:
        dernier = c.execute(select(barres.c.cloture).where(barres.c.ticker == "BBBB")
                            .order_by(barres.c.seance.desc())).first()[0]
    ok = controler(moteur, regles, cal, pf, Proposition("BBBB", "ACHAT", 1, round(dernier * 1.07), round(dernier * 0.9),
                                                        date(2026, 11, 30), "r"), SOIR)
    assert all(n != "Prix cohérent" or o for n, o, _ in ok.controles)          # 7 % < 7,5 % : accepté
    ko = controler(moteur, regles, cal, pf, Proposition("BBBB", "ACHAT", 1, round(dernier * 1.09), round(dernier * 0.9),
                                                        date(2026, 11, 30), "r"), SOIR)
    assert any(n == "Prix cohérent" and not o for n, o, _ in ko.controles)    # 9 % > 7,5 % : bloqué


def test_reglement_j_plus_2(moteur, cal):
    pf = Portefeuille(moteur, cal, "PAPER")
    lundi = datetime(2026, 11, 23, 10, 0, tzinfo=timezone.utc)
    pf.deposer(120000, lundi, "Capital", "test")
    pf.acheter("AAAA", 10, 1000, 100, lundi, "t", "t")
    pf.vendre("AAAA", 10, 1100, 100, 0, lundi.replace(hour=13), "t", "t")
    assert pf.cash_disponible(date(2026, 11, 24)) < pf.cash_total()        # mardi : pas encore réglé
    assert pf.cash_disponible(date(2026, 11, 25)) == pf.cash_total()       # mercredi = J+2


# --- Lab sur les cours importés --------------------------------------------------------
def test_lab_local_ecarte_les_sauts_et_compare_a_l_indice(moteur, cal, regles):
    importer(moteur, cal, n=300, saut=True)
    res = executer_lab_local(moteur, regles, cal, horloge=lambda: SOIR)
    assert "AAAA" in res["exclus"] and len(res["resume"]) == 12
    assert all(x["masi_oos"] is not None for x in res["resume"])
    assert all(x["oos"]["frais_compte_total"] > 0 for x in res["resume"])   # tenue de compte comptée


def test_lab_refuse_historique_trop_court(moteur, cal, regles):
    importer(moteur, cal, n=60)
    with pytest.raises(ValueError, match="trop court"):
        executer_lab_local(moteur, regles, cal, horloge=lambda: SOIR)


# --- orchestre : pas de surveillance intraday en import manuel ------------------------------
def test_orchestre_mode_manuel(moteur, cal, regles):
    from app.db import messages
    from app.orchestre import Etat, cycle
    importer(moteur, cal, jour=date(2026, 11, 26))
    cycle(moteur, regles, cal, ClientBaseLocale(moteur), None, SOIR, Etat())
    with moteur.connect() as c:
        textes = [m.texte for m in c.execute(select(messages))]
    assert any("dépose le fichier" in t for t in textes)                   # rappel d'import le soir


def test_dashboard_brvm_fcfa_et_import(moteur, cal, regles):
    import re
    from fastapi.testclient import TestClient
    from app.web.main import create_app
    from app.web.securite import ConfigAuth
    auth = ConfigAuth("moi", "un-mot-de-passe-solide", "x" * 40, cookie_securise=False)
    Portefeuille(moteur, cal, "PAPER").deposer(120000, SOIR, "Capital", "test")
    c = TestClient(create_app(moteur, cal, auth, horloge=lambda: SOIR, regles_loader=lambda: regles))
    c.post("/connexion", data={"utilisateur": "moi", "mot_de_passe": "un-mot-de-passe-solide"})
    html = c.get("/").text
    assert "BRVM (Abidjan)" in html and "120 000,00 FCFA" in html and "Import des cours" in html
    jeton = re.search(r'name="csrf" value="([^"]+)"', c.get("/import-cours").text).group(1)
    r = c.post("/import-cours/apercu", data={"csrf": jeton, "origine": "test"},
               files={"fichier": ("cours.csv", csv_fictif(cal), "text/csv")})
    assert "Aperçu avant validation" in r.text and "AAAA" in r.text
    c.post("/import-cours/confirmer", data={"csrf": jeton})
    with moteur.connect() as cx:
        assert cx.execute(select(barres)).first() is not None
    r = c.post("/import-cours/apercu", data={"csrf": jeton, "origine": "test"},
               files={"fichier": ("x.pdf", b"%PDF-1.4", "application/pdf")})
    assert "Refusé" in r.text


# --- export Richbourse (.xls) : lecture des lignes (données FICTIVES) ----------------------
ENTETE_RB = ["Date", "Variation", "Valeur", "Volume Devise Total", "Cours Ajuste", "Volume Ajuste Total",
             "Cours Normal", "Volume Normal Total"]


def lignes_rb(n=5, facteur_avant=10, jour_split=2):
    from app.data.import_cours import lire_richbourse  # noqa
    rows, prix = [ENTETE_RB], 1000.0
    for i in range(n):
        d = date(2026, 11, 2 + i)
        if d.weekday() >= 5:
            continue
        var = 0.0 if len(rows) == 1 else 1.0
        prix = prix * (1 + var / 100)
        normal = prix * (facteur_avant if i < jour_split else 1)
        rows.append([d.isoformat(), var, prix * 100, prix * 100, round(prix, 4), 100.0, round(normal, 4), 100.0])
    return rows


def test_richbourse_lecture_et_fractionnement_detecte(cal):
    from app.data.import_cours import lire_richbourse
    ap = lire_richbourse(lignes_rb(), "snts", cal.seuil_variation_pct)
    assert ap.tickers == ["SNTS"] and all(b.ouverture is None and b.cloture for b in ap.barres)
    assert any("fractionnement" in a for a in ap.infos) and not ap.alertes


def test_richbourse_sans_ticker_ou_format_change_refuse(cal):
    from app.data.import_cours import lire_richbourse
    with pytest.raises(ImportRefuse, match="ticker"):
        lire_richbourse(lignes_rb(), "", cal.seuil_variation_pct)
    rows = lignes_rb()
    rows[0] = ["Date", "Cours"]
    with pytest.raises(ImportRefuse, match="Colonnes absentes"):
        lire_richbourse(rows, "SNTS", cal.seuil_variation_pct)


def test_richbourse_indice(cal):
    from app.data.import_cours import lire_richbourse
    ap = lire_richbourse(lignes_rb(), "BRVMC", cal.seuil_variation_pct)
    assert not ap.barres and ap.indices and ap.indices[0][0] == "BRVMC"


def test_lab_clotures_seulement(moteur, cal, regles):
    """Données sans ouverture/plus haut/plus bas : Lab achète et vend sur les clôtures."""
    from app.agents.lab import construire_params, simuler
    from app.data.bvc import Barre
    from datetime import timedelta
    seances, d = [], date(2025, 1, 6)
    while len(seances) < 40:
        if d.weekday() < 5:
            seances.append(d)
        d += timedelta(days=1)
    closes = [100.0] * 20 + [99.0, 105.0, 106.0, 90.0] + [90.0] * 16
    bs = [Barre("AAAA", d, None, None, None, c, 1e7, 1000, 0) for d, c in zip(seances, closes)]
    p = construire_params(regles, 2)[0]
    r = simuler({"AAAA": bs}, {"AAAA": "X"}, p, seances[0], seances[-1])
    assert r.trades and r.trades[0].prix_entree == pytest.approx(106.0 * (1 + p.slippage_pct / 100))
    assert r.trades[0].motif == "stop (vu à la clôture)"


def test_arrondi_au_seuil_tolere_mais_vrai_saut_signale(cal):
    from app.data.bvc import Barre
    b = lambda j, c: Barre("AAAA", date(2026, 11, j), None, None, None, c, 1.0, 1, 0)
    assert not sauts_suspects([b(2, 1000), b(3, 1076)], cal.seuil_variation_pct)      # +7,6 % : arrondi
    assert sauts_suspects([b(2, 1000), b(3, 1300)], cal.seuil_variation_pct)          # +30 % : suspect

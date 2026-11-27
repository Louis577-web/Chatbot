import json
from datetime import date

import pytest

from app.data.bvc import (ClientBVC, FormatInattendu, SourceIndisponible, parser_historique,
                          parser_live)
from tests.conftest import fixture_live, lire_fixture

HIST_IAM = "bvc_historique_IAM_2026-10-01_2026-11-27.json"


def test_historique_reel_iam_lu_et_trie():
    barres = parser_historique(lire_fixture(HIST_IAM), "IAM")
    assert barres[0].seance < barres[-1].seance
    assert barres[-1].seance == date(2026, 11, 27)
    assert barres[-1].cloture == 89


def test_les_deux_pages_officielles_concordent_sur_iam():
    live = parser_live(fixture_live())
    hist = parser_historique(lire_fixture(HIST_IAM), "IAM")
    assert live.seance == date(2026, 11, 27)
    assert live.cours["IAM"].dernier_cours == hist[-1].cloture


def test_valeur_suspendue_reconnue():
    assert parser_live(fixture_live()).cours["DIS"].statut == "S"


def test_format_change_ticker_inattendu():
    with pytest.raises(FormatInattendu):
        parser_historique(lire_fixture(HIST_IAM), "BCP")


@pytest.mark.parametrize("texte", ["<html>maintenance</html>", "{}", '{"items": "x"}'])
def test_format_change_reponse_illisible(texte):
    with pytest.raises(FormatInattendu):
        parser_historique(texte, "IAM")


def test_format_change_champ_manquant():
    data = json.loads(lire_fixture(HIST_IAM))
    del data["items"][0]["dernierCours"]
    with pytest.raises(FormatInattendu):
        parser_historique(json.dumps(data), "IAM")


def test_cours_aberrant_hors_plage_refuse():
    data = json.loads(lire_fixture(HIST_IAM))
    data["items"][0]["dernierCours"] = 8900          # faute de frappe x100
    with pytest.raises(FormatInattendu):
        parser_historique(json.dumps(data), "IAM")


def test_page_live_sans_actions():
    with pytest.raises(FormatInattendu):
        parser_live({"live_market": {"session": {"timestamp": 1}}})


def test_source_en_panne_http():
    client = ClientBVC(http_get=lambda url, params: (503, "Service indisponible"))
    with pytest.raises(SourceIndisponible):
        client.live()


def test_cours_absent_dans_la_source_reste_absent():
    # cas réel observé : séances de juillet 2026 avec volume mais sans cours
    data = json.loads(lire_fixture(HIST_IAM))
    data["items"][5].update(ouverture=None, dernierCours=None, plusHaut=None, plusBas=None)
    barres = parser_historique(json.dumps(data), "IAM")
    assert any(b.cloture is None for b in barres)            # jamais remplacé par une valeur inventée

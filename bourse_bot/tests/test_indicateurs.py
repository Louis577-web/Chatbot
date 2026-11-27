from app.indicateurs import croisement_haussier, moyenne_mobile


def test_moyenne_mobile():
    assert moyenne_mobile([1, 2, 3, 4], 2) == [None, 1.5, 2.5, 3.5]


def test_croisement_haussier_detecte():
    closes = [10] * 20 + [9, 12]          # hier sous la moyenne, aujourd'hui au-dessus
    assert croisement_haussier(closes, 20)


def test_pas_de_croisement_si_deja_au_dessus():
    closes = [10] * 20 + [11, 12]
    assert not croisement_haussier(closes, 20)


def test_historique_insuffisant_pas_de_signal():
    assert not croisement_haussier([1, 2, 3], 20)

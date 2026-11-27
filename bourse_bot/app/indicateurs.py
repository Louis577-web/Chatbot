"""Calculs déterministes (aucune IA) : moyennes mobiles et croisements."""
from __future__ import annotations


def moyenne_mobile(valeurs: list[float], n: int) -> list[float | None]:
    if n <= 0:
        raise ValueError("La période doit être positive.")
    res: list[float | None] = []
    somme = 0.0
    for i, v in enumerate(valeurs):
        somme += v
        if i >= n:
            somme -= valeurs[i - n]
        res.append(somme / n if i >= n - 1 else None)
    return res


def croisement_haussier(clotures: list[float], n: int) -> bool:
    """Vrai si la DERNIÈRE clôture passe au-dessus de sa moyenne mobile n jours :
    hier clôture <= moyenne, aujourd'hui clôture > moyenne.
    Faux s'il n'y a pas assez d'historique (n + 1 clôtures minimum)."""
    if len(clotures) < n + 1:
        return False
    mm = moyenne_mobile(clotures, n)
    return clotures[-2] <= mm[-2] and clotures[-1] > mm[-1]

"""Frais d'un ordre — ESTIMATIONS tant que regles.yaml > frais.verifie est false."""
from __future__ import annotations


def frais_ordre(montant: float, cfg: dict, minimum_courtage_ht: float | None = None) -> dict:
    """Frais d'un ordre (achat ou vente) d'un montant brut donné.
    La TVA est appliquée à toutes les commissions (hypothèse prudente)."""
    if montant <= 0:
        raise ValueError("Montant d'ordre invalide.")
    mini = minimum_courtage_ht if minimum_courtage_ht is not None else (cfg.get("courtage_minimum_mad_ht") or 0)
    courtage = max(montant * cfg["courtage_pct_ht"] / 100, mini)
    bourse = montant * cfg["commission_bourse_pct_ht"] / 100
    rl = montant * cfg["reglement_livraison_pct_ht"] / 100
    tva = (courtage + bourse + rl) * cfg["tva_pct"] / 100
    total = round(courtage + bourse + rl + tva, 2)
    return {"courtage_ht": round(courtage, 2), "bourse_ht": round(bourse, 2),
            "reglement_livraison_ht": round(rl, 2), "tva": round(tva, 2), "total": total,
            "estimation": not cfg.get("verifie", False)}

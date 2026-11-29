# Lab — stratégies de portefeuille BRVM (29/11/2026)

**Paramètres fixés AVANT de voir les résultats** (voir `app/agents/lab_allocation.py`). Aucun ajustement après coup.

- **Données** : exports Richbourse des 11 actions surveillées (cours ajustés des fractionnements, PAS des dividendes, clôtures seulement), du 27/11/2023 au 27/11/2026.
- **Capital** : 200 000 FCFA au début de chaque période.
- **Coûts** : glissement de prix de 1 %, impôt de 5 % sur chaque vente gagnante, règlement-livraison à J+2.
- **Périodes** : entraînement du 22/02/2024 au 26/12/2025 ; vérification du 29/12/2025 au 27/11/2026.

| Stratégie | Grille SGI | Entraînement (net) | Vérification (net) | Drawdown max (vérif.) | Ordres (vérif.) |
|---|---|---|---|---|---|
| S1 Panier conservé | pire cas | +49,1 % | +22,5 % | 32,9 % | 10 |
| S2 Panier + tendance MM100 | pire cas | +21,6 % | +29,6 % | 21,9 % | 50 |
| S3 Momentum 6 mois, top 4 | pire cas | +25,3 % | +12,6 % | 31,6 % | 44 |
| S1 Panier conservé | meilleur cas | +64,6 % | +29,6 % | 31,0 % | 10 |
| S2 Panier + tendance MM100 | meilleur cas | +40,7 % | +42,4 % | 20,4 % | 49 |
| S3 Momentum 6 mois, top 4 | meilleur cas | +50,0 % | +25,1 % | 30,1 % | 43 |

Pour comparaison, la règle initiale (croisement de moyenne mobile, sorties à +10 % / −7 %) obtenait **de −6 % à −34 %** en vérification.

## Pourquoi ces chiffres ne sont PAS une promesse
1. **Marché très haussier.** La BRVM a fortement monté de 2024 à 2026. Ces stratégies captent surtout la hausse du marché ; elles perdraient dans un marché baissier prolongé.
2. **Biais de sélection.** Les 11 actions ont été choisies en novembre 2026 parce qu'elles étaient actives *aujourd'hui*. En 2023, on n'aurait pas forcément choisi les mêmes.
3. **Historique court.** 3 ans, une seule phase de marché.
4. **Pas de vainqueur net.** S1 gagne la période d'entraînement, S2 la période de vérification (avec une baisse maximale plus faible).
5. **Indice BRVM Composite pas encore importé** : la comparaison officielle avec le marché manque.
6. **Dividendes non comptés** : ils amélioreraient surtout S1 et S2, qui gardent les actions longtemps.

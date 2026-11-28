# Lab — fiche agent

**Mission (1 ligne) :** tester chaque règle sur 3 ans de cours officiels réels, frais et impôts compris, et dire honnêtement si elle fait mieux que le MASI.

## Ce qu'il lit
- `config/regles.yaml` : les règles d'entrée et de sortie, le risque, les limites, les frais estimés, le slippage.
- L'historique **ajusté** officiel de mes 10 actions (3 ans, la profondeur gratuite maximale).
- Le **MASI Rentabilité Net** (dividendes réinvestis, nets d'impôt), lu dans les résumés hebdomadaires officiels.

## Ce qu'il produit
Pour chaque combinaison (3 jeux de sorties × 2 moyennes × 3 hypothèses de frais minimum par ordre) et pour chaque période (entraînement, puis vérification) :
- nombre de trades, taux de réussite, gain moyen et perte moyenne, profit factor ;
- drawdown maximal, rendement net, frais et impôts ;
- la comparaison avec le MASI ;
- des **alertes** : trop peu de trades, résultat trop beau, sur-ajustement, ou moins bien que le MASI.

## Quand il tourne
À la demande, quand on ajoute ou change une règle. Il ne tourne jamais en boucle.

## Outils et sources
Python, simulation jour par jour, code fixe sans IA. Sources : casablanca-bourse.com (API d'historique et PDF hebdomadaires).

## Ce qu'il n'a JAMAIS le droit de faire
- Regarder le futur : l'achat se fait à l'ouverture du lendemain du signal, jamais au cours du signal.
- Combler un trou de données.
- Choisir après coup la combinaison qui « a eu de la chance ».
- Valider une règle à ma place : il présente les résultats, c'est moi qui décide.

## Comment vérifier qu'il marche
- `pytest tests/test_lab.py` : ces tests couvrent le gap sous le stop, le stop et l'objectif touchés le même jour (on suppose le stop), le cash bloqué jusqu'à J+3, l'impôt, le jour sans cours et l'absence de regard vers le futur.
- Page **Backtests** du dashboard.
- Pour vérifier à la main un trade de la page Backtests, compare-le aux cours de la page « Cours » du site officiel.

## Premier résultat (28/11/2026)
Les 18 combinaisons perdent de l'argent, et toutes font moins bien que le MASI.

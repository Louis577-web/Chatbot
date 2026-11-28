# Journal — fiche agent

**Mission (1 ligne) :** tout noter (signaux, décisions, blocages, tickets, exécutions, réglages) avec leur raison, et rédiger la revue de la semaine.

## Ce qu'il lit et ce qu'il produit
Tous les agents écrivent dans le journal au fil de l'eau. Le journal est **en ajout seul** : la base de données refuse toute modification et toute suppression.

Chaque vendredi soir, il rédige une **revue de la semaine** : résultat brut et net, signaux, propositions, opérations, principaux blocages, et un rappel si aucune règle n'est validée.

## Outils
Le texte de la revue est produit par du code fixe, à partir des chiffres de la base. Une IA pourra plus tard servir à mieux rédiger, mais jamais à décider.

## Ce qu'il n'a JAMAIS le droit de faire
Modifier ou effacer une ligne, ou inventer un chiffre.

## Comment vérifier qu'il marche
- Ouvre la page **Journal** du dashboard.
- Lance les tests `test_journal_en_ajout_seul` et `test_historique_des_operations_ni_modifiable_ni_supprimable`.

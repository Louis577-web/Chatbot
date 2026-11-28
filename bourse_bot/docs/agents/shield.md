# Shield — fiche agent

**Mission (1 ligne) :** vérifier chaque proposition contre mes règles chiffrées et bloquer tout ce qui dépasse. Shield a toujours le dernier mot.

## Ce qu'il lit
- Mes règles et mon portefeuille (reconstruit à partir de l'historique des opérations).
- Les derniers cours, le calendrier officiel et l'état du système (arrêt d'urgence, suspension).

## Ce qu'il produit
Un **verdict** : autorisé ou bloqué. Il contient la liste de ses 17 contrôles, chacun avec son détail, ainsi que le risque en MAD, en % du capital, et le risque en cas de gap.

## Ses contrôles
- Arrêt d'urgence ou suspension en cours.
- Uniquement des actions de la Bourse de Casablanca (pas de dérivés, d'obligations, d'OPCVM ni de droits).
- Séance ouverte, et uniquement la séance en cours ou la suivante.
- Donnée fraîche, et prix limite cohérent (moins de 6 % d'écart avec le dernier cours).
- Pour un achat :
  - valeur présente dans ma liste et prix maximum de 300 MAD ;
  - **stop obligatoire** ;
  - **risque de 1 % maximum**, frais compris, avec le scénario de gap affiché ;
  - cash disponible, hors ventes pas encore réglées (J+3) ;
  - au plus 20 % du capital par valeur et 40 % par secteur ;
  - au plus 5 % du volume moyen échangé.
- Pour une vente : jamais plus que la quantité détenue.
- Pas de doublon.
- En mode RÉEL : la règle doit avoir été validée par Lab.

## Les limites de pertes
Une perte de 3 % sur la journée, de 5 % sur la semaine, ou **3 pertes consécutives** déclenchent la suspension de tous les nouveaux tickets. **Rien ne repart sans ton accord** : il faut taper « REACTIVER » sur la page Shield.

## Le kill switch
Le gros bouton rouge de la page Shield (il faut taper « ARRET ») suspend en quelques secondes tous les signaux, propositions et tickets. Pour reprendre, il faut taper « REPRENDRE ».

## Quand il tourne
À chaque proposition, de nouveau au moment de ton accord, et chaque soir pour les limites de pertes.

## Ce qu'il n'a JAMAIS le droit de faire
- Dépendre d'une IA.
- Repartir tout seul après un arrêt.
- Bloquer l'alerte d'un stop touché. Vendre réduit le risque : cette alerte passe même pendant un arrêt d'urgence.

## Comment vérifier qu'il marche
`pytest tests/test_flux_complet.py -k shield`, ainsi que les tests du kill switch et des limites.

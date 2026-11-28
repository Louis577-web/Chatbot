# Coordinateur — fiche agent

**Mission (1 ligne) :** être le SEUL agent qui me parle, sur Telegram et sur le dashboard.

## Ce qu'il envoie
- **Chaque soir de séance**, un résumé :
  - le MASI et mes 10 valeurs ;
  - ce qu'a fait Scout et l'état de chaque agent ;
  - mon portefeuille et mon P&L ;
  - ce que Shield a bloqué ;
  - les propositions pour demain, et **LA décision attendue**.
- **En séance, seulement l'urgent** : stop touché, proposition qui expire dans l'heure, donnée périmée, agent silencieux.
- **Pour chaque proposition**, une demande d'accord avec deux boutons : ✅ Approuver / ❌ Refuser.
- **Le vendredi**, la revue de la semaine.

Tous les messages restent aussi visibles sur le dashboard, dans la vue d'ensemble. Une même alerte n'est jamais envoyée deux fois.

## Sécurité Telegram
- Le jeton du bot et ton identifiant de conversation sont gardés **uniquement** dans les variables d'environnement.
- Les boutons pressés par quelqu'un d'autre que toi sont ignorés.
- Le jeton n'apparaît jamais dans les journaux.

## Ce qu'il n'a JAMAIS le droit de faire
- Agir sur un trade sans ton accord explicite.
- Considérer un ordre comme exécuté sans ta confirmation.
- Laisser une IA décider de quoi que ce soit.

## Comment vérifier qu'il marche
- Lis le résumé du soir sur le dashboard.
- Lance le test `test_telegram_ignore_les_inconnus`.

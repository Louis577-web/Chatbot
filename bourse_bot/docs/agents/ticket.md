# Ticket — fiche agent

**Mission (1 ligne) :** transformer un trade approuvé par Shield ET par moi en ticket d'ordre clair, puis enregistrer l'exécution que je confirme.

## Ce qu'il lit
Les signaux actifs, mes règles (jeu de sortie actif, type d'ordre, marge de prix limite) et les verdicts de Shield.

## Ce qu'il produit
- Des **propositions**, qui attendent mon accord jusqu'à 9h00 le jour de la séance visée.
- Des **tickets**. Chacun indique :
  - la valeur (nom et ticker), le sens et la quantité ;
  - l'ordre à cours limité, le prix limite et la validité « jour » ;
  - le stop prévu ;
  - le montant total estimé, frais compris ;
  - la raison du trade.

  En mode PAPER, chaque ticket porte la mention **« PAPER – NE PAS SAISIR »**.
- Les **confirmations** : exécuté, partiellement exécuté, non exécuté ou annulé.

## Quand il tourne
- Le soir après la clôture, pour créer les propositions.
- À chaque décision que je prends.
- Toutes les 15 minutes en séance, pour surveiller les stops.

## Règles
- **Tant que je n'ai pas confirmé l'exécution, la position N'EXISTE PAS.**
- Deux tickets identiques ne peuvent pas coexister.
- Les confirmations aberrantes sont refusées : prix au-dessus de ma limite, prix à plus de 10 % de la limite, mauvaise quantité, statut incohérent.
- **Stop touché** : le ticket de vente est prêt immédiatement, avec une alerte urgente, et je suis relancé tant que je n'ai pas réagi.
- **Objectif atteint ou durée maximale dépassée** : c'est une simple proposition de vente, qui attend mon accord.
- **En mode PAPER**, c'est le bot qui « exécute » le ticket à partir du cours officiel du jour : si le prix limite a été touché, au meilleur entre l'ouverture et la limite ; si le volume du jour est trop faible, l'exécution est partielle.

## Ce qu'il n'a JAMAIS le droit de faire
- Envoyer un ordre : aucune API, aucun accès à mon compte titres.
- Considérer un ordre comme exécuté sans confirmation.
- Créer un ticket sans mon accord. Seule exception : la vente au stop, qui faisait déjà partie du plan que j'ai approuvé.

## Comment vérifier qu'il marche
`pytest tests/test_flux_complet.py`, et la page **Approbations** du dashboard.

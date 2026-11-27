# Scout — fiche agent

**Mission (1 ligne) :** chaque soir de séance, repérer parmi mes 10 actions celles dont le cours de clôture passe au-dessus de sa moyenne 20 ou 50 jours.

## Ce qu'il lit
- `config/regles.yaml` : ma liste d'actions, le prix maximum (300 MAD), les moyennes à tester, les filtres de liquidité.
- `config/calendrier_bvc.yaml` : jours de séance, jours fériés, horaires.
- Le site officiel de la Bourse de Casablanca :
  - l'historique des cours **ajustés** (dividendes, augmentations de capital) ;
  - la page « Live market » (cours du jour, statut traité / non traité / suspendu, variation, volume) ;
  - la valeur du MASI (enregistrée chaque soir pour les comparaisons futures).

## Ce qu'il produit
- Des **signaux** horodatés en UTC (affichés à l'heure de Casablanca), avec la règle déclenchée, le cours, la moyenne, la séance visée (le prochain jour d'ouverture) et la source. Un signal est **actif** ou **bloqué**, avec la raison.
- Des lignes de **journal** pour tout le reste : blocages, filtres, alertes de liquidité, pannes.
- Un **battement de cœur** : vert (tout va bien), orange (blocages ou calendrier manquant), rouge (source en panne).

## Quand il tourne
Chaque jour de séance, **30 minutes après la clôture** (15h30 + 30 min = vers 16h00, heure de Casablanca), une seule fois par séance. Les week-ends et jours fériés, il se repose. Si la source est en panne, il réessaie toutes les 30 minutes.

## Outils et sources
Python, code fixe et testé (**aucune IA**). Source unique : casablanca-bourse.com, en usage personnel et privé, avec 12 requêtes par jour environ. Les cours sont différés de 15 minutes, ce qui est sans effet puisque Scout travaille après la clôture.

## Ce qu'il n'a JAMAIS le droit de faire
- Créer un ticket d'ordre, acheter, vendre ou modifier le portefeuille.
- Inventer ou « boucher » un cours manquant.
- Produire un signal si :
  - la donnée est périmée ou si les deux pages officielles se contredisent (écart de plus de 1 %) ;
  - la valeur est suspendue, ou ne s'est pas échangée aujourd'hui ;
  - le volume est trop faible pour revendre facilement ;
  - la séance suivante est inconnue (calendrier non publié) ;
  - le cours touche presque le seuil de variation maximale du jour.
- Se connecter à un compte de banque ou de société de bourse.

## Comment vérifier qu'il marche
1. Lancer les tests : `.venv/bin/python -m pytest -q`. Ils doivent tous passer (« passed »).
2. Lancer une analyse : `.venv/bin/python -m app.cli scout`, puis l'état : `.venv/bin/python -m app.cli etat`.
3. Vérifier un signal à la main : additionner les 20 dernières clôtures, diviser par 20, et comparer au cours du jour.

## Limites connues (honnêteté)
- **Une seule source.** Le contrôle « deux pages concordent » compare deux pages **du même fournisseur** : c'est un contrôle de cohérence, pas une vraie seconde source.
- **Le mode de cotation** (continu ou fixing) n'est pas fourni par la source. Le seuil de prudence est donc fixé à 6 %, le plus bas des deux seuils.
- **La source a des trous réels** (par exemple du 14 au 22 juillet 2026, sur toutes les valeurs) : la moyenne est alors déclarée incalculable.
- **Un signal n'est pas un conseil d'achat.** Il dit seulement que ta règle s'est déclenchée. C'est Lab qui dira si cette règle a de la valeur, puis Shield qui décidera si un trade est permis.

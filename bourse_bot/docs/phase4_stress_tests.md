# Phase 4 — Stress tests (28/11/2026)

**Résultat : 169 tests automatiques passent.** Commande : `.venv/bin/python -m pytest -q`

Lors de cette phase, **4 problèmes réels ont été trouvés et corrigés** ; ils sont marqués 🔧 dans le tableau.

| # | Scénario | Ce qui se passe | Correctif / preuve (test) |
|---|---|---|---|
| 1 | Ticket en double | Une 2e proposition identique n'est pas recréée, et Shield bloque tout ticket si un autre est déjà ouvert pour la même valeur et le même sens. | `test_s01_ticket_en_double_bloque`, `test_deux_fois_la_meme_proposition_pas_de_doublon` |
| 2 | 🔧 Stop touché sans réaction | **Bug trouvé** : les relances étaient prises pour des doublons et jamais envoyées. Désormais : un ticket de vente unique, puis une relance toutes les 30 minutes tant que tu ne réagis pas. | `cle_relance_stop` · `test_s02_relances_stop`, `test_stop_touche_ticket_de_vente_pret_sans_doublon` |
| 3 | Mauvaise taille de position | Shield bloque : risque de plus de 1 %, cash insuffisant, plus de 20 % sur une valeur, plus de 40 % sur un secteur, plus de 5 % du volume moyen, quantité non entière. | `test_s03_…`, `test_shield_bloque[*]` |
| 4 | Source en panne | Scout passe au rouge, aucun signal n'est produit, nouvel essai toutes les 30 minutes, et le Coordinateur envoie une alerte urgente. | `test_source_en_panne_ou_format_change` |
| 5 | Source figée | La date de séance affichée par la source n'est pas celle du jour : « donnée périmée », aucun signal. Shield vérifie aussi la fraîcheur à chaque proposition. | `test_donnee_figee_ou_perimee`, `test_shield_bloque_donnee_perimee` |
| 6 | La source change de format | Un champ disparu, un JSON illisible ou un ticker inattendu sont refusés (« format modifié »). | `test_format_change_*` |
| 7 | Deux sources en désaccord | Écart de plus de 1 % entre l'historique et la page du jour : blocage. *Limite : ces deux pages viennent du même fournisseur, ce n'est donc pas une vraie seconde source (option gratuite).* | `test_deux_pages_en_desaccord` |
| 8 | Valeur qui ne s'échange plus | Pas de signal sans échange le jour même, et alerte d'illiquidité après 3 séances sans échange. | `test_valeur_qui_ne_s_echange_plus`, `test_volume_nul_aujourd_hui_pas_de_signal` |
| 9 | Cours bloqué au seuil de variation | Variation de 6 % ou plus : signal bloqué (risque de gap). | `test_cours_au_seuil_de_variation_bloque_le_signal` |
| 10 | Valeur suspendue | Aucun signal. | `test_valeur_suspendue` |
| 11 | Fuseau horaire et changement d'heure | Tout est stocké en UTC. La conversion vers l'heure de Casablanca s'appuie sur la base officielle des fuseaux horaires, et une heure sans fuseau est refusée. | `test_changement_d_heure_gere_par_la_base_officielle`, `test_heure_sans_fuseau_refusee` |
| 12 | 🔧 Jour férié, séance du Ramadan | Jours fériés : déjà gérés, et une fête religieuse non confirmée compte comme jour fermé. **Il manquait les horaires du Ramadan** : ils sont maintenant pris en compte jour par jour, avec une alerte si la séance tombe probablement pendant le Ramadan alors que les horaires ne sont pas saisis. | `horaires_du_jour`, `ramadan_sans_horaires` · `test_s10_*`, `test_week_end_et_jour_ferie` |
| 13 | Exécution partielle | Seule la quantité réellement exécutée devient une position. | `test_execution_partielle` |
| 14 | Ticket jamais confirmé | La position N'EXISTE PAS. En mode RÉEL, le ticket expire en fin de séance, avec un message te demandant de confirmer si tu as quand même passé l'ordre. | `test_ticket_jamais_confirme_la_position_n_existe_pas` |
| 15 | Confirmation avec une faute de frappe | Sont refusés : prix au-dessus de la limite, prix à plus de 10 % de la limite, quantité fausse, statut incohérent, double confirmation. | `test_confirmation_avec_faute_de_frappe_refusee[*]`, `test_confirmation_deux_fois_refusee` |
| 16 | 🔧 Avis d'opéré illisible | **L'import n'existait pas.** Ajouté : un PDF au format inconnu, un en-tête faux, une date, un nombre ou une quantité illisibles provoquent un refus expliqué. Le bot ne devine jamais. | `app/releves.py` · `test_s14_*` |
| 17 | Redémarrage avec des positions ouvertes | Positions, stops et analyses sont relus depuis la base : rien n'est perdu ni refait. | `test_s15_…`, `test_redemarrage_reprend_sans_perte` |
| 18 | Alerte webhook rejouée | Sans objet : aucun webhook n'existe (option gratuite, sans TradingView). Le test prouve qu'aucune adresse de webhook ne répond. | `test_s16_aucun_webhook` |
| 19 | Vente d'actions non détenues, ou de plus que détenu | Refus, aussi bien au niveau du portefeuille que de Shield. | `test_vente_*`, `test_shield_bloque[…VENTE…]` |
| 20 | Achat au-delà du cash | Refus. | `test_achat_au_dela_du_cash_refuse`, `test_shield_bloque_achat_au_dela_du_cash` |
| 21 | Cash d'une vente réutilisé avant le règlement | Le cash n'est disponible qu'à J+3. | `test_cash_d_une_vente_bloque_jusqu_au_reglement_j3`, Lab `test_cash_…_j3` |
| 22 | Gap qui saute par-dessus le stop | En backtest, la vente se fait à l'ouverture (perte supérieure au stop prévu). Shield affiche le risque en cas de gap à chaque proposition. | `test_gap_sous_le_stop_…` |
| 23 | Dividende ou augmentation de capital qui fausse les prix | Cours ajustés officiels, **rafraîchis** à chaque analyse (correctif fait en Phase 1). | `test_s21_cours_ajustes_rafraichis` |
| 24 | Ticket « réel » alors que `MODE_REEL=false` | Impossible : même avec `MODE_REEL=true`, il manque la phrase « go live », donc tout reste en PAPER avec la mention « PAPER – NE PAS SAISIR ». | `test_s22_*`, `test_double_verrou_mode_reel` |
| 25 | 🔧 Solde ou historique différent des relevés | **Le rapprochement n'existait pas.** Ajouté : import du relevé, aperçu, comparaison des espèces et des actions ; un écart s'affiche en ROUGE sur la vue d'ensemble et est inscrit au journal. | `test_s23_ecart_avec_releve`, `test_import_releve_pdf_refuse_puis_csv_avec_ecart_en_rouge` |

## Limites connues (honnêteté)
- **Formats des documents BMCE inconnus.** Les relevés et avis d'opéré ne sont lus qu'au format CSV défini par moi. Les vrais documents BMCE devront être ajoutés à partir d'un exemple réel.
- **Une seule vraie source de données.** Le contrôle « deux sources » compare deux pages du même fournisseur.
- **Si le worker entier s'arrête**, personne à l'intérieur ne peut alerter. Un **contrôle externe** de l'adresse `/sante` sera mis en place en Phase 5.
- **Le passage en mode RÉEL est volontairement impossible** pour l'instant : la saisie de « go live » n'est pas encore construite. Elle viendra après la Phase 6 et la checklist finale.

# Phase 0 — Vérification des sources et des règles (27/11/2026)

Légende : ✅ confirmé par une source officielle · ⚠️ sources secondaires ou en désaccord · ❌ non trouvé

## 1. Règles du marché

| Point | Résultat | Statut | Source |
|---|---|---|---|
| Fiscalité plus-values actions cotées | 15 % libératoire (art. 73-II-C CGI) | ✅ | [AMMC – Quelle fiscalité applicable ?](https://www.ammc.ma/fr/espace-epargnants/quelle-fiscalite-applicable) |
| Fiscalité dividendes | AMMC : 15 % ; sources récentes : 11,25 % en 2026 puis 10 % en 2027 (réforme LF) | ⚠️ désaccord | AMMC ; [fiscalitemaroc.com](https://fiscalitemaroc.com/fiscalite/is/guide/taux-tpa-maroc-2026/) |
| Règlement-livraison | J+3 (Maroclear) | ✅ (communiqué Maroclear 2019, rapport Cour des comptes) | [Boursenews – Maroclear](https://boursenews.ma/article/marches/indisponibilite-du-systeme-de-reglement-livraison-titres-les-clarifications-de-maroclear) |
| Seuils de variation | ±10 % (continu), ±6 % (fixing) ; ±20 % les 5 premières séances d'une introduction | ⚠️ presse de juin 2026 citant l'AMMC | [Médias24](https://medias24.com/2026/06/25/introductions-en-bourse-lammc-porte-a-20-le-seuil-de-variation-durant-les-cinq-premieres-seances-1708183/) |
| Réservation de cours | Cotation interrompue si le cours dépasserait le seuil ; ordres non exécutés si pas d'équilibre | ✅ | [AMMC – Modalités d'une séance](https://www.ammc.ma/fr/espace-epargnants/modalites-pratiques-dune-seance-boursiere) |
| Continu vs fixing | Continu = valeurs liquides ; fixing = liquidité faible/moyenne ; groupes revus chaque semestre | ✅ | AMMC (même page) |
| Horaires de séance | Pré-négociation 08h10–09h00, fixing d'ouverture 09h00–09h30, continu 09h30–15h20, fixing de clôture 15h20–15h30 (la page AMMC « 10h00–15h30 » est ancienne) | ✅ | [Bourse de Casablanca – Jours fériés / horaires](https://www.casablanca-bourse.com/market-data/jours-feries) |
| Jours fériés 2026 | 18 jours, dont 8 fêtes religieuses « estimatives » (±1–2 jours) | ✅ | même page |
| Jours fériés 2027 | Non publiés au 27/11/2026 | ❌ | — |
| Heure légale | La base officielle des fuseaux (tzdata 2026e) donne UTC+0 pour Casablanca au 27/11/2026 ; l'horloge du site de la Bourse concorde | ✅ | tzdata + en-tête du site |
| Conditions d'utilisation du site | Reproduction autorisée « aux fins exclusives d'information pour un usage personnel et privé » ; usage commercial et redistribution interdits | ✅ | [Mentions légales](https://www.casablanca-bourse.com/apropos/mentions-legales) |
| Cours en direct | « Les cours sont en différé de 15 minutes », indices en temps réel | ✅ | [Live market – Actions](https://www.casablanca-bourse.com/live-market/actions) |

## 2. Frais (pour un particulier) — tout est ESTIMATION

| Frais | Valeur citée | Statut |
|---|---|---|
| Courtage | 0,2 % à 0,6 % HT (0,6 % = plafond cité) ; BMCE Capital Bourse ≈ 0,6 % (article ancien) | ⚠️ |
| Minimum par ordre | Inconnu chez BMCE (exemple : 20 MAD chez un autre courtier) | ❌ |
| Commission Bourse | 0,1 % HT | ⚠️ |
| Règlement-livraison | jusqu'à 0,2 % HT | ⚠️ |
| TVA | 10 % sur les commissions | ⚠️ |
| Droits de garde | ≈ 0,1 % à 0,4 % par an selon l'établissement | ⚠️ |

Sources : [La Vie éco](https://www.lavieeco.com/argent/bourse-attention-aux-commissions-qui-peuvent-plomber-votre-plus-value-6255/), [casabourse.ma](https://casabourse.ma/academy/frais-fiscalite-taxes-bourse-casablanca/), [marocfacile.com](https://marocfacile.com/outils/frais-bourse).

## 3. BMCE Capital Bourse (société de bourse de Bank of Africa)

- Ouverture de compte 100 % en ligne et application **BK Bourse** (iOS/Android) : ✅ ([Le Matin](https://lematin.ma/economie/bmce-capital-bourse-lance-louverture-digitale-du-compte-en-bourse/196350), [Infomédiaire](https://www.infomediaire.net/bmce-capital-bourse-lance-lapplication-bk-bourse/)).
- Grille tarifaire : **non publiée sur son site** ❌ → à demander par écrit.
- API d'ordres pour particuliers : **aucune trouvée** ; le site se présente comme un service de « réception et transmission d'ordres ». → exécution manuelle confirmée.
- Compte de démonstration : non trouvé ❌ → utiliser e-Bourse.ma.
- Conditions du site : toute reproduction est interdite sans autorisation écrite → **le bot ne lira pas les cours sur ce site**.

## 4. Sources de données de marché

| Source | Délai | Fiabilité | Utilisable ? |
|---|---|---|---|
| casablanca-bourse.com (officiel) — **source choisie (option gratuite)** | Cours différés de 15 min ; indices en temps réel | Haute (officielle) | Oui, usage personnel et privé, à faible fréquence, sans redistribution. Le site envoie un certificat HTTPS incomplet : le maillon public manquant (Sectigo DV R36, empreinte SHA-256 8C:54:C3:34:…:EF:22:E0, récupéré sur crt.sh) est rangé dans `certs/` ; la vérification HTTPS reste complète |
| TradingView | Selon l'échange (souvent différé pour la BVC, à vérifier) | Bonne | Webhooks dès l'abonnement **Essential ≈ 14,95 $/mois — ESTIMATION** (2FA exigée) |
| Bibliothèques communautaires (Casabourse, casased…) | — | Non garantie, ruptures fréquentes | À tester seulement en complément, jamais seule |
| oanor (API payante) | — | Inconnue | Tarif inconnu |

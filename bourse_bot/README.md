# Assistant d'investissement — BRVM (et Bourse de Casablanca)

Équipe d'agents (Scout, Lab, Shield, Ticket, Journal, Coordinateur) qui surveille
tes actions, teste tes règles et prépare des tickets d'ordre que **tu** saisis toi-même
chez ta SGI. Mode **PAPER** (portefeuille fictif) par défaut.

## Marché actif : variable `MARCHE`
- `BRVM` (par défaut) : **import manuel des cours**. Aucune source n'autorise la collecte
  automatique (BRVM, Richbourse, Sikafinance) : tu exportes les cours toi-même et tu les
  déposes sur la page « Import des cours ». Montants en FCFA, règlement J+2, seuil ±7,5 %.
- `BVC` : Bourse de Casablanca, lecture automatique du site officiel (usage personnel autorisé).

## Fichiers
- `config/regles_brvm.yaml` / `config/regles.yaml` : tes règles, commentées en français.
- `config/calendrier_brvm.yaml` / `config/calendrier_bvc.yaml` : séances, jours fériés, règles du marché.
- `docs/` : sources vérifiées, fiches des agents, rapport des stress tests.
- `.env.example` : la liste des secrets (sans valeurs). Le vrai `.env` n'est jamais sur git.

## Lancer
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./tester.sh                                              # tous les tests (BVC puis BRVM)
MARCHE=BRVM .venv/bin/python -m app.cli init             # portefeuille fictif
MARCHE=BRVM .venv/bin/uvicorn app.web.main:create_app --factory --port 8000   # dashboard
MARCHE=BRVM .venv/bin/python -m app.worker               # fonctionnement continu
```

État : **BRVM — stratégie S2 « Panier + tendance » active en PAPER (choisie le 29/11/2026)**. Prochaine étape : mise en ligne 24/7 (Phase 5).

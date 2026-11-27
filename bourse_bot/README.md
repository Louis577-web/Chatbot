# Assistant d'investissement — Bourse de Casablanca

Équipe d'agents (Scout, Lab, Shield, Ticket, Journal, Coordinateur) qui surveille
tes actions, teste tes règles et prépare des tickets d'ordre que **tu** saisis toi-même.
Mode **PAPER** (portefeuille fictif) par défaut.

- `config/regles.yaml` : toutes tes règles, commentées en français.
- `config/calendrier_bvc.yaml` : séances et jours fériés.
- `docs/phase0_sources.md` : ce qui a été vérifié, avec les sources.
- `.env.example` : la liste des secrets (sans valeurs). Le vrai `.env` n'est jamais sur git.

État : **Phase 1 terminée (Scout + portefeuille fictif) — en attente de validation**.

## Lancer
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q          # tests
.venv/bin/python -m app.cli init       # portefeuille fictif
.venv/bin/python -m app.cli scout      # analyse du jour
.venv/bin/python -m app.worker         # fonctionnement continu
```

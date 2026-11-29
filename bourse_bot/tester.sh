#!/usr/bin/env bash
# Lance toutes les suites de tests : Bourse de Casablanca puis BRVM (le marché est fixé au démarrage).
set -e
cd "$(dirname "$0")"
MARCHE=BVC .venv/bin/python -m pytest -q tests
MARCHE=BRVM .venv/bin/python -m pytest -q tests_brvm
# Pour tester aussi sur Postgres : TEST_DATABASE_URL=postgresql+psycopg://utilisateur:motdepasse@hote/base ./tester.sh

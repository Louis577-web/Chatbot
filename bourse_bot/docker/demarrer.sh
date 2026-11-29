#!/bin/sh
# Copie les règles par défaut au premier démarrage (sans jamais écraser tes réglages).
set -e
for f in /app/config_defaut/*.yaml; do
  [ -f "/app/config/$(basename "$f")" ] || cp "$f" /app/config/
done
case "$1" in
  web)    exec uvicorn app.web.main:create_app --factory --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers ;;
  worker) exec python -m app.worker ;;
  init)   exec python -m app.cli init ;;
  *)      exec "$@" ;;
esac

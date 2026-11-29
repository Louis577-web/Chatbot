# Image unique pour le dashboard (web) et les agents (worker).
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MARCHE=BRVM MODE_REEL=false TZ=UTC
# pdftotext (lecture des PDF officiels)
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY config ./config_defaut
COPY certs ./certs
# Les règles vivent sur un volume persistant (/app/config), initialisé au premier démarrage.
COPY docker/demarrer.sh /demarrer.sh
RUN chmod +x /demarrer.sh && useradd -m bot && mkdir -p /app/config /app/data && chown -R bot /app
USER bot
EXPOSE 8000
ENTRYPOINT ["/demarrer.sh"]
CMD ["web"]

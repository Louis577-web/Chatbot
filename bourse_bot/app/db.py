"""Base de données (SQLite en local, Postgres en production).

Les tables « journal » et « operations » sont en AJOUT SEUL : la base refuse
toute modification ou suppression (une correction s'ajoute comme une ligne).
"""
from __future__ import annotations

import json
import os
from datetime import datetime

from sqlalchemy import (Column, Date, Float, Integer, MetaData, String, Table, Text,
                        UniqueConstraint, create_engine, event, insert, select, text)
from sqlalchemy.engine import Engine

from .config import BASE_DIR
from .temps import iso_utc

metadata = MetaData()

barres = Table(
    "barres", metadata,
    Column("ticker", String(16), nullable=False),
    Column("seance", Date, nullable=False),
    Column("ouverture", Float), Column("plus_haut", Float), Column("plus_bas", Float),
    Column("cloture", Float),                       # None = cours absent de la source
    Column("volume_mad", Float), Column("quantite", Integer), Column("nb_transactions", Integer),
    Column("source", String(120), nullable=False),
    Column("recupere_le_utc", String(32), nullable=False),
    UniqueConstraint("ticker", "seance"),
)

indices = Table(
    "indices", metadata,
    Column("code", String(16), nullable=False),
    Column("seance", Date, nullable=False),
    Column("valeur", Float, nullable=False),
    Column("source", String(120), nullable=False),
    Column("recupere_le_utc", String(32), nullable=False),
    UniqueConstraint("code", "seance"),
)

signaux = Table(
    "signaux", metadata,
    Column("id", Integer, primary_key=True),
    Column("cree_le_utc", String(32), nullable=False),
    Column("ticker", String(16), nullable=False),
    Column("regle", String(120), nullable=False),
    Column("seance", Date, nullable=False),
    Column("seance_visee", Date),
    Column("cours", Float, nullable=False),
    Column("moyenne", Float),
    Column("statut", String(16), nullable=False),        # actif | bloque
    Column("raison", Text, nullable=False),
    Column("source", String(120), nullable=False),
    UniqueConstraint("ticker", "regle", "seance"),
)

journal = Table(
    "journal", metadata,
    Column("id", Integer, primary_key=True),
    Column("horodatage_utc", String(32), nullable=False),
    Column("agent", String(32), nullable=False),
    Column("type", String(48), nullable=False),
    Column("ticker", String(16)),
    Column("message", Text, nullable=False),
    Column("details", Text),
)

battements = Table(
    "battements", metadata,
    Column("agent", String(32), primary_key=True),
    Column("dernier_utc", String(32), nullable=False),
    Column("etat", String(8), nullable=False),           # vert | orange | rouge
    Column("message", Text),
)

executions = Table(
    "executions", metadata,
    Column("agent", String(32), nullable=False),
    Column("seance", Date, nullable=False),
    Column("termine_le_utc", String(32), nullable=False),
    UniqueConstraint("agent", "seance"),
)

operations = Table(
    "operations", metadata,
    Column("id", Integer, primary_key=True),
    Column("horodatage_utc", String(32), nullable=False),
    Column("mode", String(8), nullable=False),           # PAPER | REEL
    Column("type", String(24), nullable=False),          # DEPOT, ACHAT, VENTE, ...
    Column("ticker", String(16)),
    Column("quantite", Integer),
    Column("prix", Float),
    Column("frais", Float, nullable=False, default=0.0),
    Column("impots", Float, nullable=False, default=0.0),
    Column("montant", Float, nullable=False),            # effet sur le cash (+/-)
    Column("date_reglement", Date),
    Column("raison", Text, nullable=False),
    Column("source", String(120), nullable=False),
    Column("corrige_operation_id", Integer),
    Column("ref_journal", Integer),                      # lien vers la décision dans le journal
)

backtests = Table(
    "backtests", metadata,
    Column("id", Integer, primary_key=True),
    Column("lot", String(32), nullable=False),            # identifiant d'une exécution de Lab
    Column("cree_le_utc", String(32), nullable=False),
    Column("combinaison", String(120), nullable=False),
    Column("periode", String(16), nullable=False),         # entrainement | verification
    Column("debut", Date, nullable=False),
    Column("fin", Date, nullable=False),
    Column("metriques", Text, nullable=False),
    Column("masi_rend_pct", Float),
    Column("masi_source", Text),
    Column("alertes", Text),
    Column("hypotheses", Text, nullable=False),
    Column("source", Text, nullable=False),
)

etat_systeme = Table(
    "etat_systeme", metadata,
    Column("cle", String(48), primary_key=True),        # kill_switch | suspension_limites
    Column("valeur", String(16), nullable=False),       # actif | inactif
    Column("motif", Text),
    Column("maj_utc", String(32), nullable=False),
)

propositions = Table(
    "propositions", metadata,
    Column("id", Integer, primary_key=True),
    Column("cree_le_utc", String(32), nullable=False),
    Column("signal_id", Integer),
    Column("ticker", String(16), nullable=False),
    Column("sens", String(8), nullable=False),           # ACHAT | VENTE
    Column("quantite", Integer, nullable=False),
    Column("prix_limite", Float, nullable=False),
    Column("stop", Float),
    Column("objectif", Float),
    Column("seance_visee", Date, nullable=False),
    Column("expire_le_utc", String(32), nullable=False),
    Column("regle", String(160), nullable=False),
    Column("raison", Text, nullable=False),
    Column("statut", String(16), nullable=False),        # EN_ATTENTE | APPROUVEE | REFUSEE | EXPIREE | BLOQUEE
    Column("verdict_shield", Text, nullable=False),
    Column("risque_mad", Float), Column("risque_pct", Float), Column("risque_gap_mad", Float),
    Column("decide_le_utc", String(32)),
    Column("decide_par", String(32)),
    UniqueConstraint("ticker", "sens", "seance_visee", "regle"),
)

tickets = Table(
    "tickets", metadata,
    Column("id", Integer, primary_key=True),
    Column("proposition_id", Integer, nullable=False, unique=True),
    Column("cree_le_utc", String(32), nullable=False),
    Column("mode", String(8), nullable=False),
    Column("ticker", String(16), nullable=False),
    Column("sens", String(8), nullable=False),
    Column("quantite", Integer, nullable=False),
    Column("prix_limite", Float, nullable=False),
    Column("stop", Float),
    Column("seance_visee", Date, nullable=False),
    Column("expire_le_utc", String(32), nullable=False),
    Column("montant_estime", Float, nullable=False),
    Column("frais_estimes", Float, nullable=False),
    Column("texte", Text, nullable=False),
    Column("statut", String(16), nullable=False),        # A_SAISIR | EXECUTE | PARTIEL | NON_EXECUTE | ANNULE | EXPIRE
    Column("quantite_executee", Integer, nullable=False, default=0),
)

confirmations = Table(
    "confirmations", metadata,
    Column("id", Integer, primary_key=True),
    Column("horodatage_utc", String(32), nullable=False),
    Column("ticket_id", Integer, nullable=False),
    Column("statut", String(16), nullable=False),
    Column("quantite", Integer, nullable=False),
    Column("prix", Float),
    Column("frais", Float),
    Column("source", String(120), nullable=False),
    Column("operation_id", Integer),
)

messages = Table(
    "messages", metadata,
    Column("id", Integer, primary_key=True),
    Column("horodatage_utc", String(32), nullable=False),
    Column("urgence", String(8), nullable=False),        # soir | urgent | info
    Column("titre", String(160), nullable=False),
    Column("texte", Text, nullable=False),
    Column("envoye_telegram", String(8), nullable=False, default="non"),
    Column("cle", String(120), unique=True),             # évite d'envoyer deux fois la même alerte
)

revues = Table(
    "revues", metadata,
    Column("id", Integer, primary_key=True),
    Column("semaine", Date, nullable=False, unique=True),
    Column("cree_le_utc", String(32), nullable=False),
    Column("texte", Text, nullable=False),
)

rapprochements = Table(
    "rapprochements", metadata,
    Column("id", Integer, primary_key=True),
    Column("horodatage_utc", String(32), nullable=False),
    Column("date_releve", Date, nullable=False),
    Column("fichier", String(200), nullable=False),
    Column("resultat", String(8), nullable=False),        # ok | ecart
    Column("details", Text, nullable=False),
)

TABLES_AJOUT_SEUL = ("journal", "operations", "backtests", "confirmations", "revues", "rapprochements")


def url_par_defaut() -> str:
    url = os.environ.get("DATABASE_URL")
    if url:
        return url
    (BASE_DIR / "data").mkdir(exist_ok=True)
    from .marche import MARCHE
    nom = "bourse.sqlite3" if MARCHE == "BVC" else f"bourse_{MARCHE.lower()}.sqlite3"   # une base par marché
    return f"sqlite:///{BASE_DIR / 'data' / nom}"


def creer_moteur(url: str | None = None) -> Engine:
    moteur = create_engine(url or url_par_defaut(), future=True)
    if moteur.dialect.name == "sqlite":
        @event.listens_for(moteur, "connect")
        def _pragmas(conn, _):
            conn.execute("PRAGMA foreign_keys=ON")
    metadata.create_all(moteur)
    _migrer(moteur)
    _proteger_ajout_seul(moteur)
    return moteur


def _migrer(moteur: Engine) -> None:
    """Ajoute les colonnes apparues après la création d'une base existante (jamais de suppression)."""
    from sqlalchemy import inspect
    insp = inspect(moteur)
    for table in metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        existantes = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name not in existantes:
                with moteur.begin() as c:
                    c.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {col.name} "
                                   f"{col.type.compile(moteur.dialect)}"))


def _proteger_ajout_seul(moteur: Engine) -> None:
    with moteur.begin() as c:
        for t in TABLES_AJOUT_SEUL:
            if moteur.dialect.name == "sqlite":
                for op in ("UPDATE", "DELETE"):
                    c.execute(text(
                        f"CREATE TRIGGER IF NOT EXISTS interdit_{op.lower()}_{t} BEFORE {op} ON {t} "
                        f"BEGIN SELECT RAISE(ABORT, 'Table {t} en ajout seul : modification interdite'); END;"
                    ))
            elif moteur.dialect.name == "postgresql":
                c.execute(text(
                    "CREATE OR REPLACE FUNCTION interdit_modif() RETURNS trigger AS $$ BEGIN "
                    "RAISE EXCEPTION 'Table en ajout seul : modification interdite'; END; $$ LANGUAGE plpgsql;"
                ))
                c.execute(text(f"DROP TRIGGER IF EXISTS ajout_seul_{t} ON {t}"))
                c.execute(text(
                    f"CREATE TRIGGER ajout_seul_{t} BEFORE UPDATE OR DELETE ON {t} "
                    "FOR EACH ROW EXECUTE FUNCTION interdit_modif()"
                ))


# --- aides journal / battements -------------------------------------------
def journaliser(moteur: Engine, quand: datetime, agent: str, type_: str, message: str,
                ticker: str | None = None, details: dict | None = None) -> None:
    with moteur.begin() as c:
        c.execute(insert(journal).values(
            horodatage_utc=iso_utc(quand), agent=agent, type=type_, ticker=ticker,
            message=message, details=json.dumps(details, ensure_ascii=False, default=str) if details else None,
        ))


def battre(moteur: Engine, quand: datetime, agent: str, etat: str, message: str = "") -> None:
    if etat not in {"vert", "orange", "rouge"}:
        raise ValueError(etat)
    with moteur.begin() as c:
        existe = c.execute(select(battements.c.agent).where(battements.c.agent == agent)).first()
        valeurs = dict(dernier_utc=iso_utc(quand), etat=etat, message=message)
        if existe:
            c.execute(battements.update().where(battements.c.agent == agent).values(**valeurs))
        else:
            c.execute(insert(battements).values(agent=agent, **valeurs))

"""Import des relevés de la société de bourse et rapprochement avec le bot.

Le format réel des documents BMCE Capital Bourse n'est pas encore connu : on accepte
pour l'instant un CSV simple (modèles ci-dessous). Tout document qui ne peut pas être lu
AVEC CERTITUDE est refusé avec une explication — le bot ne devine jamais.

Relevé de portefeuille (CSV, séparateur « ; ») :
    date;element;ticker;quantite;montant_mad
    2026-11-30;ESPECES;;;1729,00
    2026-11-30;TITRE;IAM;3;

Avis d'opéré (CSV) :
    date;sens;ticker;quantite;prix;frais;impots
    2026-11-30;ACHAT;IAM;3;89,00;2,70;0
"""
from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import insert, select
from sqlalchemy.engine import Engine

from .db import journaliser, rapprochements
from .portefeuille import Portefeuille
from .temps import iso_utc
from .marche import DEVISE

TOLERANCE_MAD = 0.01


class ImportIllisible(Exception):
    """Le document ne peut pas être lu avec certitude."""


@dataclass
class Releve:
    date: date
    especes: float
    titres: dict[str, int] = field(default_factory=dict)


@dataclass
class Avis:
    date: date
    sens: str
    ticker: str
    quantite: int
    prix: float
    frais: float
    impots: float


def _nombre(s: str, ligne: int, nom: str) -> float:
    try:
        return float(s.replace(" ", "").replace(" ", "").replace(",", "."))
    except ValueError:
        raise ImportIllisible(f"Ligne {ligne} : « {s} » n'est pas un nombre lisible ({nom}).") from None


def _lire_csv(contenu: bytes, colonnes: list[str]) -> list[tuple[int, dict]]:
    if contenu[:5] == b"%PDF-":
        raise ImportIllisible("PDF reçu : le format PDF de BMCE Capital Bourse n'est pas encore connu, je ne peux pas "
                              "le lire avec certitude et je ne devine pas. Envoie le CSV, ou donne-moi un vrai "
                              "exemple pour que j'adapte la lecture.")
    try:
        texte = contenu.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ImportIllisible("Fichier illisible (encodage inconnu).") from None
    lignes = list(csv.reader(io.StringIO(texte), delimiter=";"))
    if not lignes or [c.strip().lower() for c in lignes[0]] != colonnes:
        raise ImportIllisible(f"En-tête inattendu. Attendu : {';'.join(colonnes)}")
    res = []
    for i, l in enumerate(lignes[1:], start=2):
        if not any(x.strip() for x in l):
            continue
        if len(l) != len(colonnes):
            raise ImportIllisible(f"Ligne {i} : {len(l)} colonnes au lieu de {len(colonnes)}.")
        res.append((i, dict(zip(colonnes, (x.strip() for x in l)))))
    if not res:
        raise ImportIllisible("Document vide.")
    return res


def lire_releve(contenu: bytes) -> Releve:
    lignes = _lire_csv(contenu, ["date", "element", "ticker", "quantite", "montant_mad"])
    dates, especes, titres = set(), None, {}
    for i, l in lignes:
        try:
            dates.add(date.fromisoformat(l["date"]))
        except ValueError:
            raise ImportIllisible(f"Ligne {i} : date illisible « {l['date']} » (format attendu AAAA-MM-JJ).") from None
        if l["element"].upper() == "ESPECES":
            if especes is not None:
                raise ImportIllisible(f"Ligne {i} : deux lignes ESPECES.")
            especes = _nombre(l["montant_mad"], i, "montant")
        elif l["element"].upper() == "TITRE":
            q = _nombre(l["quantite"], i, "quantité")
            if q != int(q) or q < 0 or not l["ticker"]:
                raise ImportIllisible(f"Ligne {i} : titre ou quantité invalide.")
            if l["ticker"] in titres:
                raise ImportIllisible(f"Ligne {i} : {l['ticker']} apparaît deux fois.")
            titres[l["ticker"]] = int(q)
        else:
            raise ImportIllisible(f"Ligne {i} : élément inconnu « {l['element']} ».")
    if len(dates) != 1 or especes is None:
        raise ImportIllisible("Il faut une seule date et une ligne ESPECES.")
    return Releve(dates.pop(), especes, titres)


def lire_avis(contenu: bytes) -> list[Avis]:
    res = []
    for i, l in _lire_csv(contenu, ["date", "sens", "ticker", "quantite", "prix", "frais", "impots"]):
        try:
            d = date.fromisoformat(l["date"])
        except ValueError:
            raise ImportIllisible(f"Ligne {i} : date illisible.") from None
        if l["sens"].upper() not in {"ACHAT", "VENTE"}:
            raise ImportIllisible(f"Ligne {i} : sens « {l['sens']} » inconnu.")
        q, p = _nombre(l["quantite"], i, "quantité"), _nombre(l["prix"], i, "prix")
        f, imp = _nombre(l["frais"], i, "frais"), _nombre(l["impots"], i, "impôts")
        if q != int(q) or q < 1 or p <= 0 or f < 0 or imp < 0:
            raise ImportIllisible(f"Ligne {i} : valeurs impossibles.")
        res.append(Avis(d, l["sens"].upper(), l["ticker"], int(q), p, f, imp))
    return res


def rapprocher(moteur: Engine, pf: Portefeuille, releve: Releve, fichier: str, quand: datetime) -> dict:
    """Compare le relevé au bot. Tout écart est enregistré, journalisé et affiché en ROUGE."""
    ecarts = []
    cash_bot = pf.cash_total()
    if abs(cash_bot - releve.especes) > TOLERANCE_MAD:
        ecarts.append(f"Espèces : bot {cash_bot:.2f} {DEVISE}, relevé {releve.especes:.2f} {DEVISE} "
                      f"(écart {releve.especes - cash_bot:+.2f} {DEVISE})")
    pos = {t: p.quantite for t, p in pf.positions().items()}
    for t in sorted(set(pos) | set(releve.titres)):
        if pos.get(t, 0) != releve.titres.get(t, 0):
            ecarts.append(f"{t} : bot {pos.get(t, 0)} action(s), relevé {releve.titres.get(t, 0)}")
    resultat = "ecart" if ecarts else "ok"
    with moteur.begin() as c:
        c.execute(insert(rapprochements).values(horodatage_utc=iso_utc(quand), date_releve=releve.date, fichier=fichier,
                                                resultat=resultat, details=json.dumps(ecarts, ensure_ascii=False)))
    journaliser(moteur, quand, "journal", "ecart_releve" if ecarts else "rapprochement",
                f"Rapprochement avec le relevé du {releve.date:%d/%m/%Y} : "
                + ("ÉCART — " + " ; ".join(ecarts) if ecarts else "conforme."))
    return {"resultat": resultat, "ecarts": ecarts}


def dernier_rapprochement(moteur: Engine) -> dict | None:
    with moteur.connect() as c:
        r = c.execute(select(rapprochements).order_by(rapprochements.c.id.desc()).limit(1)).mappings().first()
    return {**dict(r), "ecarts": json.loads(r["details"])} if r else None

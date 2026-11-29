"""Portefeuille fictif (PAPER) tenu par le bot, sous forme de registre en ajout seul.

Le cash et les positions sont TOUJOURS recalculés à partir de la liste des
opérations : il n'existe pas de « solde » modifiable à la main.

Garde-fous codés ici (Shield en ajoutera d'autres) :
- uniquement des actions de la Bourse de Casablanca ;
- pas de vente à découvert : on ne vend que ce qu'on détient, jamais plus ;
- pas de crédit : un achat ne peut pas dépasser le cash DISPONIBLE ;
- le cash d'une vente n'est disponible qu'après le règlement-livraison (J+3).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import insert, select
from sqlalchemy.engine import Engine

from .calendrier import Calendrier, CalendrierNonVerifie
from .db import operations
from .temps import iso_utc
from .marche import DEVISE

DELAI_REGLEMENT_SEANCES = 3
TYPES_AUTORISES = {"DEPOT", "RETRAIT", "ACHAT", "VENTE", "DIVIDENDE", "FRAIS", "DROITS_GARDE", "CORRECTION"}


class OperationRefusee(Exception):
    """Opération interdite par les règles de base (découvert, vente à découvert…)."""


@dataclass
class Position:
    ticker: str
    quantite: int
    prix_revient: float      # par action, frais d'achat inclus

    @property
    def cout_total(self) -> float:
        return self.quantite * self.prix_revient


class Portefeuille:
    def __init__(self, moteur: Engine, calendrier: Calendrier, mode: str = "PAPER"):
        if mode not in {"PAPER", "REEL"}:
            raise ValueError(mode)
        self.moteur, self.cal, self.mode = moteur, calendrier, mode

    # --- lecture -------------------------------------------------------
    def operations(self) -> list[dict]:
        with self.moteur.connect() as c:
            rows = c.execute(select(operations).where(operations.c.mode == self.mode)
                             .order_by(operations.c.id)).mappings().all()
        return [dict(r) for r in rows]

    def cash_total(self) -> float:
        return round(sum(o["montant"] for o in self.operations()), 2)

    def cash_disponible(self, le: date) -> float:
        """Cash utilisable le jour `le` : on exclut l'argent des ventes pas encore réglées."""
        total = 0.0
        for o in self.operations():
            if o["type"] == "VENTE" and o["date_reglement"] and o["date_reglement"] > le:
                continue
            total += o["montant"]
        return round(total, 2)

    def positions(self) -> dict[str, Position]:
        pos: dict[str, Position] = {}
        for o in self.operations():
            t = o["ticker"]
            if o["type"] == "ACHAT":
                p = pos.get(t) or Position(t, 0, 0.0)
                cout = p.cout_total + (-o["montant"])
                q = p.quantite + o["quantite"]
                pos[t] = Position(t, q, cout / q)
            elif o["type"] == "VENTE":
                p = pos[t]
                q = p.quantite - o["quantite"]
                if q == 0:
                    del pos[t]
                else:
                    pos[t] = Position(t, q, p.prix_revient)
        return pos

    def valeur_totale(self, derniers_cours: dict[str, float]) -> float:
        """SOLDE TOTAL = cash + valeur des actions au dernier cours connu."""
        valeur = 0.0
        for t, p in self.positions().items():
            if t not in derniers_cours:
                raise KeyError(f"Pas de cours connu pour {t} : solde incalculable.")
            valeur += p.quantite * derniers_cours[t]
        return round(self.cash_total() + valeur, 2)

    # --- écriture (ajout seul) ----------------------------------------
    def _ajouter(self, quand: datetime, **valeurs) -> int:
        if valeurs["type"] not in TYPES_AUTORISES:
            raise OperationRefusee(f"Type d'opération inconnu : {valeurs['type']}")
        if not valeurs.get("raison"):
            raise OperationRefusee("Chaque opération doit avoir une raison.")
        with self.moteur.begin() as c:
            r = c.execute(insert(operations).values(horodatage_utc=iso_utc(quand), mode=self.mode, **valeurs))
            return r.inserted_primary_key[0]

    def deposer(self, montant: float, quand: datetime, raison: str, source: str) -> int:
        if montant <= 0:
            raise OperationRefusee("Un dépôt doit être positif.")
        return self._ajouter(quand, type="DEPOT", montant=round(montant, 2), frais=0, impots=0,
                             raison=raison, source=source)

    def acheter(self, ticker: str, quantite: int, prix: float, frais: float, quand: datetime,
                raison: str, source: str, instrument: str = "action", bourse: str = "BVC",
                ref_journal: int | None = None) -> int:
        if instrument != "action" or bourse != "BVC":
            raise OperationRefusee("Seules les actions de la Bourse de Casablanca sont autorisées.")
        self._verifier_qte_prix(quantite, prix, frais)
        cout = round(quantite * prix + frais, 2)
        dispo = self.cash_disponible(self.cal.local(quand).date())
        if cout > dispo:
            raise OperationRefusee(
                f"Achat refusé : coût {cout:.2f} {DEVISE} > cash disponible {dispo:.2f} {DEVISE} "
                "(pas de crédit ; le cash des ventes non réglées n'est pas utilisable).")
        return self._ajouter(quand, type="ACHAT", ticker=ticker, quantite=quantite, prix=prix,
                             frais=round(frais, 2), impots=0, montant=-cout, raison=raison, source=source,
                             ref_journal=ref_journal)

    def vendre(self, ticker: str, quantite: int, prix: float, frais: float, impots: float,
               quand: datetime, raison: str, source: str, ref_journal: int | None = None) -> int:
        self._verifier_qte_prix(quantite, prix, frais)
        if impots < 0:
            raise OperationRefusee("Impôt négatif impossible.")
        detenu = self.positions().get(ticker)
        if detenu is None:
            raise OperationRefusee(f"Vente refusée : aucune action {ticker} détenue (pas de vente à découvert).")
        if quantite > detenu.quantite:
            raise OperationRefusee(
                f"Vente refusée : {quantite} {ticker} demandées, {detenu.quantite} détenues.")
        jour = self.cal.local(quand).date()
        try:
            reglement = self.cal.ajouter_seances(jour, self.cal.delai_reglement)
        except CalendrierNonVerifie as e:
            raise OperationRefusee(f"Date de règlement incalculable : {e}") from e
        net = round(quantite * prix - frais - impots, 2)
        return self._ajouter(quand, type="VENTE", ticker=ticker, quantite=quantite, prix=prix,
                             frais=round(frais, 2), impots=round(impots, 2), montant=net,
                             date_reglement=reglement, raison=raison, source=source, ref_journal=ref_journal)

    @staticmethod
    def _verifier_qte_prix(quantite, prix, frais):
        if not isinstance(quantite, int) or isinstance(quantite, bool) or quantite <= 0:
            raise OperationRefusee("La quantité doit être un nombre entier d'actions > 0.")
        if prix <= 0:
            raise OperationRefusee("Le prix doit être > 0.")
        if frais < 0:
            raise OperationRefusee("Frais négatifs impossibles.")

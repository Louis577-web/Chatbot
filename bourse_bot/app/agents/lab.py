"""LAB — backteste mes règles sur l'historique réel (cours ajustés officiels),
avec frais, impôt, glissement de prix (slippage), liquidité, règlement J+3,
limites d'exposition, et compare au MASI Rentabilité Net. Code déterministe.

Hypothèses prudentes (toutes affichées avec les résultats) :
- Signal à la clôture du jour J, achat à l'OUVERTURE de J+1 (+ slippage).
- Stop : si l'ouverture est déjà sous le stop (gap), on vend à l'ouverture ;
  si stop et objectif sont touchés le même jour, on suppose le stop (le pire).
- Impôt de 15 % sur chaque trade gagnant, sans compensation des pertes (prudent).
- Un jour sans cours (trou de la source) : aucune action possible ce jour-là.
- Les positions encore ouvertes à la fin sont valorisées au dernier cours.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date

from ..data.bvc import Barre
from ..frais import frais_ordre
from ..indicateurs import croisement_haussier
from ..marche import DEVISE

TROP_PEU_DE_TRADES = 30


@dataclass(frozen=True)
class Params:
    n_mm: int
    jeu: str
    objectif_pct: float | None
    stop_pct: float                 # positif, ex. 7.0
    duree_max_jours: int            # jours calendaires
    sortie_sous_mm: bool
    min_courtage: float
    capital: float
    risque_pct: float
    expo_valeur_pct: float
    expo_secteur_pct: float
    part_adv_pct: float
    prix_max: float
    slippage_pct: float
    taux_impot_pct: float
    frais_cfg: dict = field(hash=False, compare=False, default_factory=dict)
    delai_reglement: int = 3
    frais_fixes_an: float = 0.0              # tenue de compte (HT), étalée sur l'année
    conservation_pct_trimestre: float = 0.0  # droits de garde (HT) sur la valeur des titres

    @property
    def nom(self) -> str:
        return (f"MM{self.n_mm} · {self.jeu} · courtage {self.frais_cfg.get('courtage_pct_ht')} % · "
                f"minimum {self.min_courtage:.0f} {DEVISE}/ordre")


@dataclass
class Trade:
    ticker: str
    entree: date
    prix_entree: float
    quantite: int
    frais_achat: float
    sortie: date | None = None
    prix_sortie: float | None = None
    frais_vente: float = 0.0
    impot: float = 0.0
    motif: str = ""

    @property
    def cout(self) -> float:
        return self.quantite * self.prix_entree + self.frais_achat

    @property
    def pnl_net(self) -> float:
        return self.quantite * self.prix_sortie - self.frais_vente - self.impot - self.cout


@dataclass
class ResultatBacktest:
    params: Params
    debut: date
    fin: date
    trades: list[Trade]
    courbe: list[tuple[date, float]]
    refus: dict[str, int]
    ouverts: int
    frais_compte: float = 0.0

    def metriques(self) -> dict:
        t = [x for x in self.trades if x.sortie]
        gains = [x.pnl_net for x in t if x.pnl_net > 0]
        pertes = [x.pnl_net for x in t if x.pnl_net <= 0]
        vals = [v for _, v in self.courbe]
        sommet, dd = vals[0], 0.0
        for v in vals:
            sommet = max(sommet, v)
            dd = max(dd, (sommet - v) / sommet * 100)
        final = vals[-1]
        annees = max((self.fin - self.debut).days / 365.25, 1e-9)
        rend = (final / self.params.capital - 1) * 100
        return {
            "nb_trades": len(t), "taux_reussite_pct": round(len(gains) / len(t) * 100, 1) if t else None,
            "gain_moyen": round(sum(gains) / len(gains), 2) if gains else None,
            "perte_moyenne": round(sum(pertes) / len(pertes), 2) if pertes else None,
            "profit_factor": (round(sum(gains) / -sum(pertes), 2) if pertes and sum(pertes) < 0
                              else (None if not gains else math.inf)),
            "drawdown_max_pct": round(dd, 2), "rendement_net_pct": round(rend, 2),
            "rendement_annualise_pct": round(((final / self.params.capital) ** (1 / annees) - 1) * 100, 2),
            "frais_total": round(sum(x.frais_achat + x.frais_vente for x in t), 2),
            "impots_total": round(sum(x.impot for x in t), 2), "valeur_finale": round(final, 2),
            "frais_compte_total": self.frais_compte,
            "positions_ouvertes_fin": self.ouverts, "achats_refuses": dict(self.refus),
        }


def _mm_croise(closes: list[float | None], i: int, n: int) -> tuple[bool, float | None]:
    """Croisement à l'indice i, sur la fenêtre i-n..i (aucun trou toléré)."""
    if i < n:
        return False, None
    fen = closes[i - n:i + 1]
    if any(c is None for c in fen):
        return False, None
    return croisement_haussier(fen, n), sum(fen[1:]) / n


def simuler(barres: dict[str, list[Barre]], secteurs: dict[str, str], p: Params,
            debut: date, fin: date) -> ResultatBacktest:
    seances = sorted({b.seance for bs in barres.values() for b in bs if b.seance <= fin})
    idx = {d: i for i, d in enumerate(seances)}
    parjour = {t: {b.seance: b for b in bs} for t, bs in barres.items()}
    closes = {t: [(parjour[t].get(d).cloture if parjour[t].get(d) else None) for d in seances] for t in barres}
    vols = {t: [(parjour[t].get(d).volume_mad if parjour[t].get(d) else 0.0) for d in seances] for t in barres}

    cash = p.capital
    a_regler: list[tuple[int, float]] = []          # (indice de règlement, montant)
    positions: dict[str, Trade] = {}
    sortie_prevue: set[str] = set()
    entrees_prevues: list[str] = []
    trades: list[Trade] = []
    courbe: list[tuple[date, float]] = []
    refus: dict[str, int] = {}
    dernier_cours: dict[str, float] = {}
    i0 = next((i for i, d in enumerate(seances) if d >= debut), len(seances))
    frais_compte = [0.0]

    def frais(m):
        return frais_ordre(m, p.frais_cfg, p.min_courtage)["total"]

    def valeur():
        return cash + sum(a for _, a in a_regler) + sum(
            tr.quantite * dernier_cours.get(t, tr.prix_entree) for t, tr in positions.items())

    def refuser(motif):
        refus[motif] = refus.get(motif, 0) + 1

    def vendre(t, i, prix, motif):
        nonlocal cash
        tr = positions.pop(t)
        brut = tr.quantite * prix
        fv = frais(brut)
        plus_value = brut - fv - tr.cout
        tr.sortie, tr.prix_sortie, tr.frais_vente, tr.motif = seances[i], prix, fv, motif
        tr.impot = round(max(0.0, plus_value) * p.taux_impot_pct / 100, 2)
        a_regler.append((i + p.delai_reglement, brut - fv - tr.impot))   # cash disponible à J+delai
        trades.append(tr)
        sortie_prevue.discard(t)

    for i in range(i0, len(seances)):
        d = seances[i]
        # règlements arrivés à échéance
        cash += sum(a for j, a in a_regler if j <= i)
        a_regler = [(j, a) for j, a in a_regler if j > i]
        for t in barres:
            if closes[t][i] is not None:
                dernier_cours[t] = closes[t][i]
        val_veille = courbe[-1][1] if courbe else p.capital

        # 1) entrées prévues (signal de la veille) à l'ouverture
        for t in entrees_prevues:
            b = parjour[t].get(d)
            px = (b.ouverture if b.ouverture is not None else b.cloture) if b else None   # clôtures seules : achat à la clôture
            if t in positions or b is None or px is None or b.volume_mad <= 0:
                refuser("pas d'échange le lendemain du signal")
                continue
            prix = px * (1 + p.slippage_pct / 100)
            q = math.floor(val_veille * p.risque_pct / 100 / (prix * p.stop_pct / 100))
            q = min(q, math.floor(val_veille * p.expo_valeur_pct / 100 / prix))
            expo_sect = sum(tr.quantite * dernier_cours.get(x, tr.prix_entree)
                            for x, tr in positions.items() if secteurs.get(x) == secteurs.get(t))
            q = min(q, math.floor((val_veille * p.expo_secteur_pct / 100 - expo_sect) / prix))
            fenetre = vols[t][max(0, i - 20):i]
            adv = sum(fenetre) / 20 if fenetre else 0
            q = min(q, math.floor(adv * p.part_adv_pct / 100 / prix))
            while q >= 1 and q * prix + frais(q * prix) > cash:
                q -= 1
            if q < 1:
                refuser("taille < 1 action (cash, risque, exposition ou liquidité)")
                continue
            m = q * prix
            fa = frais(m)
            cash -= m + fa
            positions[t] = Trade(t, d, prix, q, fa)
        entrees_prevues = []

        # 2) sorties
        for t in list(positions):
            tr, b = positions[t], parjour[t].get(d)
            if b is None or b.cloture is None or b.volume_mad <= 0:
                continue                                    # pas d'échange : impossible de vendre
            stop = tr.prix_entree * (1 - p.stop_pct / 100)
            cible = tr.prix_entree * (1 + p.objectif_pct / 100) if p.objectif_pct else None
            if b.ouverture is None or b.plus_bas is None or b.plus_haut is None:
                # données « clôtures seulement » : tout se décide et s'exécute sur la clôture
                c = b.cloture
                if t in sortie_prevue:
                    vendre(t, i, c * (1 - p.slippage_pct / 100), "sortie prévue (moyenne ou durée)")
                    continue
                if c <= stop:
                    vendre(t, i, c * (1 - p.slippage_pct / 100), "stop (vu à la clôture)")
                    continue
                if cible and c >= cible:
                    vendre(t, i, c * (1 - p.slippage_pct / 100), "objectif atteint (clôture)")
                    continue
            elif t in sortie_prevue:
                vendre(t, i, b.ouverture * (1 - p.slippage_pct / 100), "sortie prévue (moyenne ou durée)")
            elif b.ouverture <= stop:
                vendre(t, i, b.ouverture * (1 - p.slippage_pct / 100), "GAP sous le stop : vendu à l'ouverture")
            elif b.plus_bas <= stop:
                vendre(t, i, stop * (1 - p.slippage_pct / 100), "stop touché")
            elif cible and b.plus_haut >= cible:
                vendre(t, i, max(b.ouverture, cible), "objectif atteint")
            if t in positions:
                if p.sortie_sous_mm and i >= p.n_mm - 1 and closes[t][i] is not None:
                    fen = closes[t][i - p.n_mm + 1:i + 1]
                    if all(c is not None for c in fen) and closes[t][i] < sum(fen) / p.n_mm:
                        sortie_prevue.add(t)
                if (d - tr.entree).days >= p.duree_max_jours:
                    sortie_prevue.add(t)

        # 3) signaux à la clôture
        for t in barres:
            if t in positions or closes[t][i] is None or vols[t][i] <= 0 or closes[t][i] > p.prix_max:
                continue
            croise, _ = _mm_croise(closes[t], i, p.n_mm)
            if croise:
                entrees_prevues.append(t)

        # frais fixes du compte (TVA incluse), répartis sur ~252 séances par an
        tva = 1 + p.frais_cfg.get("tva_pct", 0) / 100
        titres = sum(tr.quantite * dernier_cours.get(t, tr.prix_entree) for t, tr in positions.items())
        frais_jour = (p.frais_fixes_an / 252 + titres * p.conservation_pct_trimestre / 100 / 63) * tva
        cash -= frais_jour
        frais_compte[0] += frais_jour
        courbe.append((d, round(valeur(), 2)))

    r = ResultatBacktest(p, seances[i0] if i0 < len(seances) else debut, seances[-1], trades, courbe,
                         refus, len(positions))
    r.frais_compte = round(frais_compte[0], 2)
    return r


# ---------------------------------------------------------------------------
def alertes(m_is: dict, m_oos: dict, rend_masi_oos: float | None) -> list[str]:
    """Garde-fous de Lab : trop peu de trades, trop beau pour être vrai, sur-ajustement, MASI."""
    a = []
    for nom, m in (("période d'entraînement", m_is), ("période de vérification", m_oos)):
        if m["nb_trades"] < TROP_PEU_DE_TRADES:
            a.append(f"{nom} : seulement {m['nb_trades']} trades (< {TROP_PEU_DE_TRADES}) — résultat NON significatif.")
        pf = m["profit_factor"]
        if (pf is not None and pf > 3) or (m["taux_reussite_pct"] or 0) > 75 or m["rendement_annualise_pct"] > 50:
            a.append(f"{nom} : résultat TROP BEAU — à considérer comme un bug ou de la chance jusqu'à preuve du contraire.")
    if m_is["nb_trades"] and m_oos["nb_trades"]:
        if (m_is["rendement_net_pct"] > 0) != (m_oos["rendement_net_pct"] > 0):
            a.append("Résultat qui change de signe entre entraînement et vérification : instable / sur-ajustement possible.")
    if rend_masi_oos is not None and m_oos["rendement_net_pct"] <= rend_masi_oos:
        a.append(f"Ne fait PAS mieux que le simple achat du MASI Rentabilité Net sur la période de vérification "
                 f"({m_oos['rendement_net_pct']:+.2f} % contre {rend_masi_oos:+.2f} %).")
    return a


# ---------------------------------------------------------------------------
def hypotheses(regles: dict, source_indice: str) -> list[str]:
    f = regles["frais"]
    return [
        "Cours de la source indiquée ci-dessus. Les jours sans cours ne permettent aucune opération (pas de trou comblé).",
        "Signal à la clôture, achat à l'ouverture du lendemain ; slippage de "
        f"{regles.get('lab', {}).get('slippage_pct', 0.5)} % à l'achat et à la vente (estimation).",
        "Stop et objectif touchés le même jour : on suppose le stop (cas le pire). Gap sous le stop : vente à l'ouverture.",
        "Si la source ne donne que les CLÔTURES (ex. export Richbourse) : achat à la clôture du lendemain du signal, "
        "stops et objectifs vérifiés uniquement sur la clôture (un stop franchi en séance puis remonté n'est pas vu).",
        "Cours ajustés des fractionnements mais PAS des dividendes : un détachement de dividende apparaît comme une baisse "
        "(peut déclencher un stop) et le dividende n'est pas compté dans le gain.",
        f"Frais par ordre ({'vérifiés' if f.get('verifie') else 'ESTIMATIONS'}) : courtage {f['courtage_pct_ht']} % HT, "
        f"Bourse {f['commission_bourse_pct_ht']} % HT, règlement-livraison {f['reglement_livraison_pct_ht']} % HT, "
        f"TVA {f['tva_pct']} %. Frais fixes : tenue de compte {f.get('tenue_compte_an_ht', 0)} HT/an, "
        f"conservation {f.get('conservation_pct_trimestre_ht', 0)} % HT/trimestre, déduits chaque jour.",
        f"Impôt de {regles['fiscalite']['plus_values_actions_cotees_pct']} % sur chaque trade gagnant, sans compensation des pertes (prudent).",
        "Cash d'une vente utilisable après le règlement-livraison du marché. Pas de crédit, pas de vente à découvert.",
        "Taille : risque par trade, plafonds par valeur et par secteur, part maximale du volume moyen (voir règles).",
        f"Référence : {source_indice}.",
    ]


def construire_params(regles: dict, delai_reglement: int = 3) -> list[Params]:
    lab = regles.get("lab", {})
    res = []
    courtages = lab.get("courtages_a_tester_pct") or [None]
    for jeu, s in regles["sorties_a_tester"].items():
        for n in regles["entree"]["moyennes_a_tester_jours"]:
            for mini in lab.get("minimums_courtage_a_tester_mad", [0, 20, 50]):
              for taux in courtages:
                frais_cfg = dict(regles["frais"], **({"courtage_pct_ht": taux} if taux is not None else {}))
                res.append(Params(
                    n_mm=n, jeu=jeu, objectif_pct=s.get("objectif_gain_pct"), stop_pct=abs(s["stop_pct"]),
                    duree_max_jours=s["duree_max_semaines"] * 7, sortie_sous_mm=bool(s.get("sortie_si_cours_sous_moyenne")),
                    min_courtage=mini, capital=regles["capital"]["depart_mad"],
                    risque_pct=regles["risque"]["risque_par_trade_pct"],
                    expo_valeur_pct=regles["limites_shield"]["exposition_max_par_valeur_pct"],
                    expo_secteur_pct=regles["limites_shield"]["exposition_max_par_secteur_pct"],
                    part_adv_pct=regles["filtres"]["part_max_du_volume_moyen_pct"],
                    prix_max=regles["filtres"]["prix_max_par_action_mad"],
                    slippage_pct=lab.get("slippage_pct", 0.5),
                    taux_impot_pct=regles["fiscalite"]["plus_values_actions_cotees_pct"],
                    frais_cfg=frais_cfg, delai_reglement=delai_reglement,
                    frais_fixes_an=regles["frais"].get("tenue_compte_an_ht", 0) or 0,
                    conservation_pct_trimestre=regles["frais"].get("conservation_pct_trimestre_ht", 0) or 0))
    return res


def decouper_periodes(seances: list[date], echauffement: int = 60) -> tuple[tuple[date, date], tuple[date, date]]:
    """Entraînement = 2/3 du temps (après l'échauffement des moyennes), vérification = le dernier tiers."""
    utiles = seances[echauffement:]
    k = len(utiles) * 2 // 3
    return (utiles[0], utiles[k - 1]), (utiles[k], utiles[-1])

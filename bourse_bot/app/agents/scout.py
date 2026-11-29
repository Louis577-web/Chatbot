"""SCOUT — repère, après la clôture, les actions de ma liste dont le cours passe
au-dessus de sa moyenne mobile. Code déterministe, sans IA.

Scout ne fait QUE produire des signaux horodatés (règle + cours + source).
Il ne crée jamais de ticket, ne touche jamais au portefeuille.
Au moindre doute sur la donnée, il BLOQUE le signal et explique pourquoi.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable

from sqlalchemy import insert, select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine

from ..calendrier import Calendrier, CalendrierNonVerifie
from ..config import stop_le_plus_serre_pct
from ..data.bvc import SOURCE_DELAI, SOURCE_NOM, ClientBVC, FormatInattendu, SourceIndisponible
from ..db import barres, battre, executions, indices, iso_utc, journaliser, signaux
from ..indicateurs import croisement_haussier, moyenne_mobile
from ..temps import maintenant_utc
from ..marche import DEVISE

NOM = "scout"
# Seuils de variation officiels : ±10 % (continu), ±6 % (fixing). Le mode de cotation
# n'étant pas fourni par la source, on prend le plus bas (prudence).
SEUIL_VARIATION_PRUDENT_PCT = 6.0
MARGE_APRES_CLOTURE_MIN = 30


@dataclass
class Resultat:
    seance: date | None
    statut: str            # termine | partiel | repos | trop_tot | deja_fait | panne
    signaux: list[dict] = field(default_factory=list)
    blocages: list[dict] = field(default_factory=list)
    alertes: list[str] = field(default_factory=list)
    message: str = ""


class Scout:
    def __init__(self, moteur: Engine, regles: dict, calendrier: Calendrier, client: ClientBVC,
                 horloge: Callable[[], datetime] = maintenant_utc):
        self.moteur, self.regles, self.cal, self.client, self.horloge = moteur, regles, calendrier, client, horloge

    # ------------------------------------------------------------------
    def executer(self) -> Resultat:
        maintenant = self.horloge()
        jour = self.cal.local(maintenant).date()

        alerte_cal = self.cal.alerte_annee_suivante(jour)
        try:
            statut_jour = self.cal.statut(jour)
        except CalendrierNonVerifie as e:
            return self._fin_panne(maintenant, jour, str(e), etat="orange")

        if statut_jour != "seance":
            if statut_jour == "weekend":
                msg = "Week-end : pas de séance."
            elif statut_jour == "ferie":
                msg = f"Jour férié ({self.cal.ferie(jour)['nom']}) : pas de séance."
            else:
                msg = (f"Fête religieuse possible ({self.cal.ferie(jour)['nom']}) : "
                       "Bourse considérée fermée par prudence.")
            battre(self.moteur, maintenant, NOM, "vert", msg)
            return Resultat(jour, "repos", alertes=[alerte_cal] if alerte_cal else [], message=msg)

        cloture_utc = self.cal.heure_vers_utc(jour, self.cal.horaires_du_jour(jour)["cloture"])
        if maintenant < cloture_utc + timedelta(minutes=MARGE_APRES_CLOTURE_MIN):
            msg = "Séance pas encore clôturée : Scout attend la clôture pour travailler sur des cours définitifs."
            battre(self.moteur, maintenant, NOM, "vert", msg)
            return Resultat(jour, "trop_tot", message=msg)

        with self.moteur.connect() as c:
            if c.execute(select(executions).where(executions.c.agent == NOM,
                                                  executions.c.seance == jour)).first():
                battre(self.moteur, maintenant, NOM, "vert", "Analyse du jour déjà faite.")
                return Resultat(jour, "deja_fait", message="Analyse du jour déjà faite.")

        from .shield import systeme_suspendu
        susp = systeme_suspendu(self.moteur)
        if susp:
            battre(self.moteur, maintenant, NOM, "orange", f"Signaux suspendus : {susp}")
            return Resultat(jour, "suspendu", message=f"Signaux suspendus : {susp}")

        # --- cours du jour (page live) ---------------------------------
        try:
            live = self.client.live()
        except (SourceIndisponible, FormatInattendu) as e:
            return self._fin_panne(maintenant, jour, f"Cours du jour indisponibles : {e}")
        if live.seance != jour:
            return self._fin_panne(
                maintenant, jour,
                f"Donnée périmée : la source affiche la séance du {live.seance:%d/%m/%Y} "
                f"au lieu du {jour:%d/%m/%Y}. Aucun signal produit.")

        self._enregistrer_masi(maintenant, jour)

        res = Resultat(jour, "termine")
        if alerte_cal:
            res.alertes.append(alerte_cal)
        for action in self.regles.get("actions_surveillees") or []:
            self._analyser(action["ticker"], live, jour, maintenant, res)

        if res.statut == "termine":
            with self.moteur.begin() as c:
                c.execute(insert(executions).values(agent=NOM, seance=jour, termine_le_utc=iso_utc(maintenant)))
        etat = "rouge" if res.statut == "partiel" else ("orange" if res.blocages else "vert")
        res.message = (f"Analyse du {jour:%d/%m/%Y} terminée : {len(res.signaux)} signal(aux) actif(s), "
                       f"{len(res.blocages)} blocage(s).")
        battre(self.moteur, maintenant, NOM, etat, res.message)
        journaliser(self.moteur, maintenant, NOM, "fin_analyse", res.message,
                    details={"signaux": len(res.signaux), "blocages": len(res.blocages)})
        return res

    # ------------------------------------------------------------------
    def _analyser(self, ticker: str, live, jour: date, maintenant: datetime, res: Resultat) -> None:
        f = self.regles["filtres"]

        def bloquer(raison: str, **details):
            res.blocages.append({"ticker": ticker, "raison": raison})
            journaliser(self.moteur, maintenant, NOM, "blocage", raison, ticker=ticker, details=details or None)

        cd = live.cours.get(ticker)
        if cd is None:
            return bloquer("Valeur absente de la page officielle (radiée ou format modifié ?).")
        if cd.statut == "S":
            return bloquer("Valeur SUSPENDUE de cotation : aucun signal.")

        try:
            hist = self.client.historique(ticker, fin=jour)
        except (SourceIndisponible, FormatInattendu) as e:
            res.statut = "partiel"            # analyse à refaire : le worker réessaiera
            return bloquer(f"Historique indisponible : {e}")
        self._enregistrer_barres(hist, maintenant)
        if not hist:
            return bloquer("Historique vide.")

        derniere = hist[-1]
        par_date = {b.seance: b for b in hist}

        # séances consécutives sans échange (ligne absente ou volume nul), en remontant depuis aujourd'hui
        try:
            recentes = self.cal.dernieres_seances(jour, 60)
        except CalendrierNonVerifie as e:
            return bloquer(f"Calendrier incomplet : {e}")
        sans_echange = 0
        for d in reversed(recentes):
            b = par_date.get(d)
            if b is not None and b.volume_mad > 0:
                break
            sans_echange += 1
        if sans_echange >= f["alerte_si_aucun_echange_seances"]:
            msg = (f"{ticker} ne s'échange plus depuis {sans_echange} séances : valeur illiquide, "
                   "impossible d'acheter ou de revendre facilement.")
            res.alertes.append(msg)
            journaliser(self.moteur, maintenant, NOM, "alerte_liquidite", msg, ticker=ticker)
        if sans_echange > 0 or derniere.seance != jour:
            return bloquer("Aucun échange aujourd'hui : pas de cours de clôture du jour, pas de signal.")
        if derniere.cloture is None:
            return bloquer("Cours de clôture du jour absent de la source : pas de signal (on ne devine pas).")

        # cohérence entre les deux pages officielles (même fournisseur : contrôle interne)
        ecart = abs(derniere.cloture - cd.dernier_cours) / cd.dernier_cours * 100
        if ecart > self.regles["donnees"]["ecart_max_entre_sources_pct"]:
            return bloquer(f"Cours incohérents entre historique ({derniere.cloture}) et page live "
                           f"({cd.dernier_cours}) : écart {ecart:.2f} %.")

        if derniere.cloture > f["prix_max_par_action_mad"]:
            journaliser(self.moteur, maintenant, NOM, "filtre",
                        f"Cours {derniere.cloture} {DEVISE} > {f['prix_max_par_action_mad']} {DEVISE} : ignorée.", ticker=ticker)
            return

        # liquidité : volume moyen sur les N dernières séances (séance sans échange = 0)
        n_vol = f["volume_moyen_jours"]
        try:
            dernieres = self.cal.dernieres_seances(jour, n_vol)
        except CalendrierNonVerifie as e:
            return bloquer(f"Volume moyen incalculable : {e}")
        vol_moyen = sum(par_date[d].volume_mad if d in par_date else 0.0 for d in dernieres) / n_vol
        capital = self.regles["capital"]["depart_mad"]
        taille_max = capital * self.regles["risque"]["risque_par_trade_pct"] / stop_le_plus_serre_pct(self.regles)
        plafond = vol_moyen * f["part_max_du_volume_moyen_pct"] / 100
        if taille_max > plafond:
            return bloquer(f"Liquidité insuffisante : achat prévu jusqu'à {taille_max:.0f} {DEVISE}, "
                           f"plafond {plafond:.0f} {DEVISE} ({f['part_max_du_volume_moyen_pct']} % du volume moyen "
                           f"{n_vol} séances de {vol_moyen:.0f} {DEVISE}).")

        seuil_proche = (cd.variation_pct is not None and abs(cd.variation_pct) >= self.cal.seuil_variation_pct - 0.05)

        try:
            seance_visee = self.cal.seance_suivante(jour)
            raison_seance = None
        except CalendrierNonVerifie as e:
            seance_visee, raison_seance = None, str(e)

        for n in self.regles["entree"]["moyennes_a_tester_jours"]:
            if len(hist) < n + 1:
                journaliser(self.moteur, maintenant, NOM, "historique_insuffisant",
                            f"MM{n} : {len(hist)} séances d'historique, {n + 1} nécessaires.", ticker=ticker)
                continue
            fenetre = hist[-(n + 1):]
            trous = [b.seance for b in fenetre if b.cloture is None]
            dates_fenetre = {b.seance for b in fenetre}
            trous += [d for d in self.cal.seances_entre(fenetre[0].seance, jour) if d not in dates_fenetre]
            if trous:
                bloquer(f"MM{n} incalculable : cours absent dans la source pour "
                        f"{', '.join(f'{d:%d/%m/%Y}' for d in sorted(trous)[:5])} (on ne comble pas les trous).")
                continue
            clotures = [b.cloture for b in fenetre]
            if not croisement_haussier(clotures, n):
                continue
            mm = moyenne_mobile(clotures, n)[-1]
            regle = f"Clôture au-dessus de la moyenne mobile {n} jours"
            raisons_blocage = []
            if seuil_proche:
                raisons_blocage.append(f"variation du jour {cd.variation_pct:+.2f} % proche du seuil maximal : "
                                       "cours peut-être bloqué, risque de gap")
            if raison_seance:
                raisons_blocage.append(raison_seance)
            if seance_visee and self.cal.date_incertaine(seance_visee):
                raisons_blocage.append("séance suivante proche d'une fête religieuse non confirmée")
            statut = "bloque" if raisons_blocage else "actif"
            raison = (f"{ticker} clôture à {derniere.cloture:.2f} {DEVISE} le {jour:%d/%m/%Y}, au-dessus de sa "
                      f"moyenne {n} jours ({mm:.2f} {DEVISE}) alors qu'elle était en dessous la veille.")
            if raisons_blocage:
                raison += " BLOQUÉ : " + " ; ".join(raisons_blocage) + "."
            sig = dict(cree_le_utc=iso_utc(maintenant), ticker=ticker, regle=regle, seance=jour,
                       seance_visee=seance_visee, cours=derniere.cloture, moyenne=round(mm, 4),
                       statut=statut, raison=raison, source=f"{SOURCE_NOM}, {SOURCE_DELAI}")
            self._enregistrer_signal(sig)
            journaliser(self.moteur, maintenant, NOM, "signal" if statut == "actif" else "blocage",
                        raison, ticker=ticker, details={"regle": regle, "moyenne": mm})
            (res.signaux if statut == "actif" else res.blocages).append(
                sig if statut == "actif" else {"ticker": ticker, "raison": raison})

    # ------------------------------------------------------------------
    def _fin_panne(self, maintenant, jour, message, etat="rouge") -> Resultat:
        battre(self.moteur, maintenant, NOM, etat, message)
        journaliser(self.moteur, maintenant, NOM, "panne_donnees", message)
        return Resultat(jour, "panne", blocages=[{"ticker": None, "raison": message}], message=message)

    def _upsert_ignorer(self, table, lignes: list[dict], cles: list[str] | None = None) -> None:
        """Insère ; en cas de doublon, ignore (cles=None) ou met à jour la ligne (cles = colonnes uniques)."""
        if not lignes:
            return
        if self.moteur.dialect.name == "sqlite":
            ins = sqlite_insert(table)
        else:
            from sqlalchemy.dialects.postgresql import insert as pg_insert
            ins = pg_insert(table)
        if cles:
            maj = {k: ins.excluded[k] for k in lignes[0] if k not in cles}
            ins = ins.on_conflict_do_update(index_elements=cles, set_=maj)
        else:
            ins = ins.on_conflict_do_nothing()
        with self.moteur.begin() as c:
            c.execute(ins, lignes)

    def _enregistrer_barres(self, hist, maintenant) -> None:
        self._upsert_ignorer(barres, [dict(
            ticker=b.ticker, seance=b.seance, ouverture=b.ouverture, plus_haut=b.plus_haut, plus_bas=b.plus_bas,
            cloture=b.cloture, volume_mad=b.volume_mad, quantite=b.quantite, nb_transactions=b.nb_transactions,
            source=f"{SOURCE_NOM} (cours ajustés)", recupere_le_utc=iso_utc(maintenant)) for b in hist],
            cles=["ticker", "seance"])   # les cours ajustés changent après un dividende : on rafraîchit

    def _enregistrer_signal(self, sig: dict) -> None:
        self._upsert_ignorer(signaux, [sig])

    def _enregistrer_masi(self, maintenant, jour) -> None:
        try:
            idx = self.client.indices()
        except (SourceIndisponible, FormatInattendu) as e:
            journaliser(self.moteur, maintenant, NOM, "panne_donnees", f"Indice MASI indisponible : {e}")
            return
        if "MASI" not in idx:          # mode import manuel : les indices arrivent par l'import
            return
        self._upsert_ignorer(indices, [dict(code="MASI", seance=jour, valeur=idx["MASI"], source=SOURCE_NOM,
                                            recupere_le_utc=iso_utc(maintenant))])

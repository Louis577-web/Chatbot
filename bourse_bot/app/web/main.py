"""Dashboard web (FastAPI). Lancer en local :
    .venv/bin/uvicorn app.web.main:app --port 8000
Toutes les pages (sauf /connexion et /sante) exigent d'être connecté.
"""
from __future__ import annotations

import csv
import io
import os
from datetime import date, datetime
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from sqlalchemy import select
from sqlalchemy.engine import Engine
from starlette.middleware.sessions import SessionMiddleware

from ..calendrier import Calendrier
from ..config import charger_calendrier, charger_regles
from ..db import backtests, creer_moteur, journal, journaliser, signaux
from ..marche import DEVISE, NOM_MARCHE
from ..mode import MENTION_PAPER, mode_courant
from ..portefeuille import Portefeuille
from ..temps import maintenant_utc, vers_casa
from .. import vues
from .graphiques import svg_courbe
from .securite import ConfigAuth, Verrou, identifiants_valides

ICI = Path(__file__).parent
COLONNES_OPS = ["Date et heure (Casablanca)", "Valeur", "Ticker", "Type", "Quantité", "Prix", "Frais", "Impôts",
                "Montant", "Solde espèces après", "Gain/perte réalisé", "Raison", "Réf. journal", "Source"]


def _mad(v, signe=False) -> str:
    if v is None:
        return "—"
    s = f"{v:+,.2f}" if signe else f"{v:,.2f}"
    return s.replace(",", " ").replace(".", ",") + " " + DEVISE


def _pct(v, signe=True) -> str:
    if v is None:
        return "—"
    return (f"{v:+.2f}" if signe else f"{v:.2f}").replace(".", ",") + " %"


def _heure(dt) -> str:
    if dt is None:
        return "—"
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt)
    return vers_casa(dt).strftime("%d/%m/%Y %H:%M")


def create_app(moteur: Engine | None = None, cal: Calendrier | None = None,
               auth: ConfigAuth | None = None, horloge: Callable[[], datetime] = maintenant_utc,
               regles_loader: Callable[[], dict] = charger_regles) -> FastAPI:
    moteur = moteur or creer_moteur()
    cal = cal or Calendrier(charger_calendrier())
    auth = auth or ConfigAuth.depuis_env()
    auth.verifier()
    verrou = Verrou()

    app = FastAPI(title="Assistant BVC", docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(SessionMiddleware, secret_key=auth.secret_session, session_cookie="session_bvc",
                       max_age=12 * 3600, same_site="strict", https_only=auth.cookie_securise)
    app.mount("/static", StaticFiles(directory=ICI / "static"), name="static")
    tpl = Jinja2Templates(directory=ICI / "templates")
    tpl.env.filters.update(mad=_mad, pct=_pct, heure=_heure)
    from ..marche import MARCHE
    tpl.env.globals.update(devise=DEVISE, nom_marche=NOM_MARCHE, import_manuel=(MARCHE != "BVC"))

    @app.middleware("http")
    async def entetes_securite(request: Request, call_next):
        r = await call_next(request)
        r.headers.update({
            "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; "
                                       "script-src 'self'; frame-ancestors 'none'",
            "Cache-Control": "no-store",
        })
        return r

    def _dernier_rappro():
        from ..releves import dernier_rapprochement
        return dernier_rapprochement(moteur)

    def _derniers_messages():
        from ..db import messages
        with moteur.connect() as c:
            return [dict(x) for x in c.execute(select(messages).order_by(messages.c.id.desc()).limit(8)).mappings()]

    def connecte(request: Request) -> bool:
        return request.session.get("ok") is True

    def page(request: Request, nom: str, **ctx) -> HTMLResponse:
        regles = regles_loader()
        mode = mode_courant(os.environ.get("MODE_REEL"), None)
        return tpl.TemplateResponse(request, nom, {
            "mode": mode, "mention_paper": MENTION_PAPER, "page": nom.split(".")[0],
            "maintenant": horloge(), **ctx, "noms": {a["ticker"]: a["nom"] for a in regles.get("actions_surveillees") or []},
        })

    def exiger(request: Request):
        return None if connecte(request) else RedirectResponse("/connexion", status_code=303)

    # --- santé (pour l'hébergeur, ne révèle aucune donnée) --------------
    @app.get("/sante")
    def sante():
        return {"ok": True}

    # --- connexion -----------------------------------------------------------
    @app.get("/connexion", response_class=HTMLResponse)
    def connexion_form(request: Request):
        return tpl.TemplateResponse(request, "connexion.html", {"erreur": None})

    @app.post("/connexion")
    def connexion(request: Request, utilisateur: str = Form(...), mot_de_passe: str = Form(...)):
        maintenant = horloge()
        if verrou.est_bloque(maintenant):
            return tpl.TemplateResponse(request, "connexion.html", {
                "erreur": "Trop d'essais ratés : connexion bloquée 15 minutes."}, status_code=429)
        if identifiants_valides(auth, utilisateur, mot_de_passe):
            verrou.reussite()
            request.session.clear()
            request.session["ok"] = True
            journaliser(moteur, maintenant, "dashboard", "connexion", "Connexion réussie au dashboard.")
            return RedirectResponse("/", status_code=303)
        if verrou.echec(maintenant):
            journaliser(moteur, maintenant, "dashboard", "securite",
                        "5 essais de connexion ratés : connexion bloquée 15 minutes.")
        return tpl.TemplateResponse(request, "connexion.html", {
            "erreur": "Identifiant ou mot de passe incorrect."}, status_code=401)

    @app.post("/deconnexion")
    def deconnexion(request: Request):
        request.session.clear()
        return RedirectResponse("/connexion", status_code=303)

    # --- vue d'ensemble ------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def vue_ensemble(request: Request):
        if (r := exiger(request)):
            return r
        regles = regles_loader()
        maintenant = horloge()
        aujourd_hui = vers_casa(maintenant).date()
        pf = Portefeuille(moteur, cal, "PAPER")
        ops = pf.operations()
        positions = pf.positions()
        lignes_pos, valeur_actions, cours_manquant = [], 0.0, False
        for t, p in positions.items():
            dc = vues.dernier_cours(moteur, t)
            if dc is None:
                cours_manquant = True
            else:
                valeur_actions += p.quantite * dc["cloture"]
            lignes_pos.append({"ticker": t, "quantite": p.quantite, "cours": dc})
        cash = pf.cash_total()
        solde = None if cours_manquant else round(cash + valeur_actions, 2)
        courbe = vues.courbe_valeur(moteur, ops, cal, aujourd_hui)
        apports = courbe[-1].apports if courbe else 0.0
        debut = courbe[0].jour if courbe else None
        return page(request, "vue_ensemble.html",
                    solde=solde, cash=cash, valeur_actions=round(valeur_actions, 2), cours_manquant=cours_manquant,
                    apports=apports, variation=(round(solde - apports, 2) if solde is not None and ops else None),
                    variation_pct=(round((solde - apports) / apports * 100, 2) if solde is not None and apports else None),
                    debut=debut, maj=vues.derniere_maj_cours(moteur), pnl=vues.pnl(courbe),
                    dd=vues.drawdown([p.valeur for p in courbe]), courbe_svg=Markup(svg_courbe(courbe)),
                    nb_points=len(courbe), masi=vues.comparaison_masi(moteur, debut, cal.data.get("indice_reference", "MASI")) if debut else None,
                    agents=vues.etat_agents(moteur, maintenant, regles["surveillance"]["alerte_silence_agent_minutes"]),
                    disponible=pf.cash_disponible(aujourd_hui), positions=lignes_pos,
                    messages=_derniers_messages(), rapprochement=_dernier_rappro())

    # --- historique des opérations -------------------------------------------
    def ops_filtrees(du: str, au: str, ticker: str, type_: str, q: str) -> list[dict]:
        ops = vues.operations_enrichies(Portefeuille(moteur, cal, "PAPER").operations())
        if du:
            ops = [o for o in ops if o["jour_casa"] >= date.fromisoformat(du)]
        if au:
            ops = [o for o in ops if o["jour_casa"] <= date.fromisoformat(au)]
        if ticker:
            ops = [o for o in ops if (o["ticker"] or "") == ticker]
        if type_:
            ops = [o for o in ops if o["type"] == type_]
        if q:
            ql = q.lower()
            ops = [o for o in ops if ql in " ".join(str(o.get(k) or "") for k in ("ticker", "raison", "source", "type")).lower()]
        return list(reversed(ops))         # plus récente en premier

    def totaux(ops):
        return {k: round(sum(o[k] or 0 for o in ops), 2) for k in ("frais", "impots", "montant")} | {
            "pnl_realise": round(sum(o["pnl_realise"] or 0 for o in ops), 2)}

    @app.get("/operations", response_class=HTMLResponse)
    def historique(request: Request, du: str = "", au: str = "", ticker: str = "", type: str = "", q: str = ""):
        if (r := exiger(request)):
            return r
        ops = ops_filtrees(du, au, ticker, type, q)
        tous = vues.operations_enrichies(Portefeuille(moteur, cal, "PAPER").operations())
        return page(request, "operations.html", ops=ops, totaux=totaux(ops),
                    filtres={"du": du, "au": au, "ticker": ticker, "type": type, "q": q},
                    tickers=sorted({o["ticker"] for o in tous if o["ticker"]}),
                    types=sorted({o["type"] for o in tous}))

    def lignes_export(ops, noms):
        for o in ops:
            yield [_heure(o["horodatage_utc"]), noms.get(o["ticker"] or "", ""), o["ticker"] or "", o["type"],
                   o["quantite"], o["prix"], o["frais"], o["impots"], o["montant"], o["solde_apres"],
                   o["pnl_realise"], o["raison"], o["ref_journal"], o["source"]]

    @app.get("/operations.csv")
    def export_csv(request: Request, du: str = "", au: str = "", ticker: str = "", type: str = "", q: str = ""):
        if (r := exiger(request)):
            return r
        ops = ops_filtrees(du, au, ticker, type, q)
        noms = {a["ticker"]: a["nom"] for a in regles_loader().get("actions_surveillees") or []}
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow(["MODE PAPER — portefeuille fictif"])
        w.writerow(COLONNES_OPS)
        for ligne in lignes_export(ops, noms):
            w.writerow(["" if v is None else (f"{v:.2f}".replace(".", ",") if isinstance(v, float) else v) for v in ligne])
        t = totaux(ops)
        w.writerow(["TOTAL", "", "", "", "", "", f"{t['frais']:.2f}".replace(".", ","),
                    f"{t['impots']:.2f}".replace(".", ","), f"{t['montant']:.2f}".replace(".", ","), "",
                    f"{t['pnl_realise']:.2f}".replace(".", ","), "", "", ""])
        return Response(("﻿" + buf.getvalue()).encode("utf-8"), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="historique_operations.csv"'})

    @app.get("/operations.xlsx")
    def export_xlsx(request: Request, du: str = "", au: str = "", ticker: str = "", type: str = "", q: str = ""):
        if (r := exiger(request)):
            return r
        from openpyxl import Workbook
        ops = ops_filtrees(du, au, ticker, type, q)
        noms = {a["ticker"]: a["nom"] for a in regles_loader().get("actions_surveillees") or []}
        wb = Workbook()
        ws = wb.active
        ws.title = "Opérations (PAPER)"
        ws.append(["MODE PAPER — portefeuille fictif"])
        ws.append(COLONNES_OPS)
        for ligne in lignes_export(ops, noms):
            ws.append(ligne)
        t = totaux(ops)
        ws.append(["TOTAL", None, None, None, None, None, t["frais"], t["impots"], t["montant"], None, t["pnl_realise"]])
        buf = io.BytesIO()
        wb.save(buf)
        return Response(buf.getvalue(),
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": 'attachment; filename="historique_operations.xlsx"'})

    # --- journal ---------------------------------------------------------------
    @app.get("/journal", response_class=HTMLResponse)
    def page_journal(request: Request, agent: str = "", type: str = "", q: str = ""):
        if (r := exiger(request)):
            return r
        req = select(journal).order_by(journal.c.id.desc())
        if agent:
            req = req.where(journal.c.agent == agent)
        if type:
            req = req.where(journal.c.type == type)
        if q:
            req = req.where(journal.c.message.ilike(f"%{q}%"))
        with moteur.connect() as c:
            lignes = [dict(x) for x in c.execute(req.limit(300)).mappings()]
            agents = [x[0] for x in c.execute(select(journal.c.agent).distinct())]
            types = [x[0] for x in c.execute(select(journal.c.type).distinct())]
        return page(request, "journal.html", lignes=lignes, agents=sorted(agents), types=sorted(types),
                    filtres={"agent": agent, "type": type, "q": q})

    # --- signaux -----------------------------------------------------------------
    @app.get("/signaux", response_class=HTMLResponse)
    def page_signaux(request: Request):
        if (r := exiger(request)):
            return r
        with moteur.connect() as c:
            lignes = [dict(x) for x in c.execute(select(signaux).order_by(signaux.c.id.desc()).limit(200)).mappings()]
        return page(request, "signaux.html", lignes=lignes)

    # --- protection des formulaires (jeton anti-falsification) ---------------------
    import secrets as _secrets

    def jeton(request: Request) -> str:
        if "csrf" not in request.session:
            request.session["csrf"] = _secrets.token_urlsafe(24)
        return request.session["csrf"]

    def verifier_jeton(request: Request, recu: str) -> bool:
        return bool(recu) and recu == request.session.get("csrf")

    tpl.env.globals["jeton"] = jeton

    def contexte_ticket():
        from ..agents.ticket import Contexte
        mode = mode_courant(os.environ.get("MODE_REEL"), None)
        return Contexte(moteur, regles_loader(), cal, Portefeuille(moteur, cal, mode), mode)

    # --- approbations et tickets ---------------------------------------------------
    @app.get("/approbations", response_class=HTMLResponse)
    def page_approbations(request: Request, msg: str = ""):
        if (r := exiger(request)):
            return r
        import json
        from ..db import propositions, tickets
        with moteur.connect() as c:
            props = [dict(x) for x in c.execute(select(propositions).order_by(propositions.c.id.desc()).limit(50)).mappings()]
            tks = [dict(x) for x in c.execute(select(tickets).order_by(tickets.c.id.desc()).limit(50)).mappings()]
        for p_ in props:
            p_["controles"] = json.loads(p_["verdict_shield"])
        return page(request, "approbations.html", props=props, tickets=tks, msg=msg)

    @app.post("/approbations/{pid}")
    def approuver(request: Request, pid: int, decision: str = Form(...), csrf: str = Form("")):
        if (r := exiger(request)):
            return r
        if not verifier_jeton(request, csrf):
            return RedirectResponse("/approbations?msg=Formulaire+expir%C3%A9", status_code=303)
        from ..agents.ticket import decider
        from urllib.parse import quote
        res = decider(contexte_ticket(), pid, decision == "ok", horloge(), "dashboard")
        return RedirectResponse(f"/approbations?msg={quote(res)}", status_code=303)

    @app.post("/tickets/{tid}/confirmer")
    def confirmer_ticket(request: Request, tid: int, statut: str = Form(...), quantite: int = Form(0),
                         prix: str = Form(""), frais: str = Form(""), csrf: str = Form("")):
        if (r := exiger(request)):
            return r
        from urllib.parse import quote
        if not verifier_jeton(request, csrf):
            return RedirectResponse("/approbations?msg=Formulaire+expir%C3%A9", status_code=303)
        from ..agents.ticket import ConfirmationRefusee, confirmer
        def nombre(x):
            return float(x.replace(",", ".")) if x.strip() else None
        try:
            res = confirmer(contexte_ticket(), tid, statut, quantite, nombre(prix), nombre(frais), horloge(),
                            "confirmation manuelle (dashboard)")
        except (ConfirmationRefusee, ValueError) as e:
            res = f"REFUSÉ : {e}"
        return RedirectResponse(f"/approbations?msg={quote(res)}", status_code=303)

    # --- positions ----------------------------------------------------------------------
    @app.get("/positions", response_class=HTMLResponse)
    def page_positions(request: Request):
        if (r := exiger(request)):
            return r
        from ..agents.ticket import plans_positions
        ctx = contexte_ticket()
        regles = ctx.regles
        secteurs = {a["ticker"]: a["secteur"] for a in regles.get("actions_surveillees") or []}
        plans = plans_positions(ctx)
        lignes, total_actions, manque = [], 0.0, False
        for t, p_ in ctx.pf.positions().items():
            dc = vues.dernier_cours(moteur, t)
            cours = dc["cloture"] if dc else None
            valeur = p_.quantite * cours if cours else None
            manque |= valeur is None
            total_actions += valeur or 0
            stop = plans.get(t, {}).get("stop")
            lignes.append({"ticker": t, "secteur": secteurs.get(t, "?"), "quantite": p_.quantite,
                           "prix_revient": p_.prix_revient, "cours": dc, "valeur": valeur,
                           "latent": (valeur - p_.cout_total) if valeur is not None else None,
                           "stop": stop, "distance_stop": ((cours / stop - 1) * 100) if cours and stop else None})
        solde = ctx.pf.cash_total() + total_actions
        par_secteur: dict[str, float] = {}
        for l in lignes:
            l["poids"] = (l["valeur"] / solde * 100) if l["valeur"] is not None and solde else None
            par_secteur[l["secteur"]] = par_secteur.get(l["secteur"], 0) + (l["poids"] or 0)
        return page(request, "positions.html", lignes=lignes, par_secteur=par_secteur, manque=manque, solde=solde)

    # --- shield ---------------------------------------------------------------------------
    @app.get("/shield", response_class=HTMLResponse)
    def page_shield(request: Request, msg: str = ""):
        if (r := exiger(request)):
            return r
        from ..agents.shield import KILL_SWITCH, SUSPENSION, lire_etat
        regles = regles_loader()
        with moteur.connect() as c:
            blocs = [dict(x) for x in c.execute(select(journal).where(journal.c.agent == "shield", journal.c.type == "blocage")
                                                 .order_by(journal.c.id.desc()).limit(50)).mappings()]
        pf = Portefeuille(moteur, cal, "PAPER")
        courbe = vues.courbe_valeur(moteur, pf.operations(), cal, vers_casa(horloge()).date())
        ventes = [o for o in vues.operations_enrichies(pf.operations()) if o["type"] == "VENTE"]
        serie = 0
        for o in reversed(ventes):
            if (o["pnl_realise"] or 0) < 0:
                serie += 1
            else:
                break
        return page(request, "shield.html", kill=lire_etat(moteur, KILL_SWITCH), susp=lire_etat(moteur, SUSPENSION),
                    blocs=blocs, pnl=vues.pnl(courbe), serie=serie, lim=regles["limites_shield"], msg=msg,
                    valeur=courbe[-1].valeur if courbe else None)

    @app.post("/shield/kill")
    def kill(request: Request, action: str = Form(...), confirmation: str = Form(""), csrf: str = Form("")):
        if (r := exiger(request)):
            return r
        from ..agents.shield import KILL_SWITCH, SUSPENSION, ecrire_etat
        from urllib.parse import quote
        if not verifier_jeton(request, csrf):
            return RedirectResponse("/shield?msg=Formulaire+expir%C3%A9", status_code=303)
        attendu = {"arreter": "ARRET", "reprendre": "REPRENDRE", "reactiver": "REACTIVER"}.get(action)
        if confirmation.strip().upper() != attendu:
            return RedirectResponse(f"/shield?msg={quote(f'Rien fait : tape exactement {attendu} pour confirmer.')}", status_code=303)
        cle = KILL_SWITCH if action in {"arreter", "reprendre"} else SUSPENSION
        ecrire_etat(moteur, cle, action == "arreter", f"action « {action} » depuis le dashboard", horloge(), "toi")
        return RedirectResponse(f"/shield?msg={quote('Fait.')}", status_code=303)

    # --- réglages -----------------------------------------------------------------------------
    from ..config import CHEMIN_REGLES

    @app.get("/reglages", response_class=HTMLResponse)
    def page_reglages(request: Request, msg: str = ""):
        if (r := exiger(request)):
            return r
        return page(request, "reglages.html", contenu=CHEMIN_REGLES.read_text(encoding="utf-8"), apercu=None, msg=msg)

    @app.post("/reglages/apercu", response_class=HTMLResponse)
    def apercu_reglages(request: Request, contenu: str = Form(...), csrf: str = Form("")):
        if (r := exiger(request)):
            return r
        import difflib, tempfile
        from ..config import ErreurConfig
        if not verifier_jeton(request, csrf):
            return RedirectResponse("/reglages?msg=Formulaire+expir%C3%A9", status_code=303)
        avant = CHEMIN_REGLES.read_text(encoding="utf-8")
        contenu = contenu.replace("\r\n", "\n")
        erreur = None
        try:
            with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False, encoding="utf-8") as f:
                f.write(contenu)
            charger_regles(f.name)
        except Exception as e:          # YAML invalide ou règle obligatoire manquante
            erreur = f"Fichier refusé : {e}"
        finally:
            os.unlink(f.name)
        diff = list(difflib.unified_diff(avant.splitlines(), contenu.splitlines(), "avant", "après", lineterm="", n=1))
        request.session["reglages_attente"] = contenu if not erreur else None
        return page(request, "reglages.html", contenu=contenu, apercu=diff, erreur=erreur, msg="")

    @app.post("/reglages/confirmer")
    def confirmer_reglages(request: Request, csrf: str = Form("")):
        if (r := exiger(request)):
            return r
        import difflib
        contenu = request.session.pop("reglages_attente", None)
        if not verifier_jeton(request, csrf) or not contenu:
            return RedirectResponse("/reglages?msg=Aucune+modification+en+attente", status_code=303)
        avant = CHEMIN_REGLES.read_text(encoding="utf-8")
        diff = "\n".join(difflib.unified_diff(avant.splitlines(), contenu.splitlines(), "avant", "après", lineterm="", n=0))
        CHEMIN_REGLES.write_text(contenu, encoding="utf-8")
        journaliser(moteur, horloge(), "dashboard", "reglages", "Règles modifiées depuis le dashboard.", details={"diff": diff})
        return RedirectResponse("/reglages?msg=R%C3%A8gles+enregistr%C3%A9es+et+journalis%C3%A9es", status_code=303)

    # --- relevés et rapprochement ---------------------------------------------------

    @app.get("/releves", response_class=HTMLResponse)
    def page_releves(request: Request, msg: str = ""):
        if (r := exiger(request)):
            return r
        from ..releves import dernier_rapprochement
        return page(request, "releves.html", apercu=None, erreur=None, msg=msg, dernier=dernier_rapprochement(moteur))

    @app.post("/releves/apercu", response_class=HTMLResponse)
    async def apercu_releve(request: Request, fichier: UploadFile = File(...), csrf: str = Form("")):
        if (r := exiger(request)):
            return r
        import base64
        from ..releves import ImportIllisible, dernier_rapprochement, lire_releve
        if not verifier_jeton(request, csrf):
            return RedirectResponse("/releves?msg=Formulaire+expir%C3%A9", status_code=303)
        contenu = await fichier.read()
        if len(contenu) > 2_000_000:
            return page(request, "releves.html", apercu=None, erreur="Fichier trop gros.", msg="", dernier=None)
        try:
            rel = lire_releve(contenu)
        except ImportIllisible as e:
            return page(request, "releves.html", apercu=None, erreur=str(e), msg="", dernier=dernier_rapprochement(moteur))
        request.session["releve_attente"] = {"b64": base64.b64encode(contenu).decode(), "nom": fichier.filename or "relevé"}
        return page(request, "releves.html", apercu=rel, erreur=None, msg="", dernier=dernier_rapprochement(moteur))

    @app.post("/releves/confirmer")
    def confirmer_releve(request: Request, csrf: str = Form("")):
        if (r := exiger(request)):
            return r
        import base64
        from urllib.parse import quote
        from ..releves import lire_releve, rapprocher
        att = request.session.pop("releve_attente", None)
        if not verifier_jeton(request, csrf) or not att:
            return RedirectResponse("/releves?msg=Aucun+relev%C3%A9+en+attente", status_code=303)
        rel = lire_releve(base64.b64decode(att["b64"]))
        mode = mode_courant(os.environ.get("MODE_REEL"), None)
        res = rapprocher(moteur, Portefeuille(moteur, cal, mode), rel, att["nom"], horloge())
        txt = "Conforme : le bot correspond au relevé." if res["resultat"] == "ok" else "ÉCART : " + " ; ".join(res["ecarts"])
        return RedirectResponse(f"/releves?msg={quote(txt)}", status_code=303)

    # --- import manuel des cours (BRVM) ---------------------------------------------
    @app.get("/import-cours", response_class=HTMLResponse)
    def page_import(request: Request, msg: str = ""):
        if (r := exiger(request)):
            return r
        return page(request, "import_cours.html", apercu=None, erreur=None, msg=msg)

    @app.post("/import-cours/apercu", response_class=HTMLResponse)
    async def apercu_import(request: Request, fichier: UploadFile = File(...), origine: str = Form(""),
                            ticker: str = Form(""), csrf: str = Form("")):
        if (r := exiger(request)):
            return r
        import base64
        from ..data.import_cours import ImportRefuse, lire_auto
        if not verifier_jeton(request, csrf):
            return RedirectResponse("/import-cours?msg=Formulaire+expir%C3%A9", status_code=303)
        contenu = await fichier.read()
        if len(contenu) > 10_000_000:
            return page(request, "import_cours.html", apercu=None, erreur="Fichier trop gros (10 Mo max).", msg="")
        try:
            ap = lire_auto(contenu, cal.seuil_variation_pct, ticker)
        except ImportRefuse as e:
            return page(request, "import_cours.html", apercu=None, erreur=str(e), msg="")
        request.session["import_attente"] = {"b64": base64.b64encode(contenu).decode(), "ticker": ticker,
                                             "nom": fichier.filename or "fichier",
                                             "origine": origine.strip()[:80] or "origine non précisée"}
        inconnus = sorted(set(ap.tickers) - {a["ticker"] for a in regles_loader().get("actions_surveillees") or []})
        return page(request, "import_cours.html", apercu=ap, erreur=None, msg="", inconnus=inconnus)

    @app.post("/import-cours/confirmer")
    def confirmer_import(request: Request, csrf: str = Form("")):
        if (r := exiger(request)):
            return r
        import base64
        from urllib.parse import quote
        from ..data.import_cours import enregistrer, lire_auto
        att = request.session.pop("import_attente", None)
        if not verifier_jeton(request, csrf) or not att:
            return RedirectResponse("/import-cours?msg=Aucun+import+en+attente", status_code=303)
        ap = lire_auto(base64.b64decode(att["b64"]), cal.seuil_variation_pct, att.get("ticker", ""))
        quand = horloge()
        source = f"Export {att['origine']} importé manuellement le {vers_casa(quand):%d/%m/%Y %H:%M} ({att['nom']})"
        return RedirectResponse(f"/import-cours?msg={quote(enregistrer(moteur, ap, source, quand))}", status_code=303)

    @app.post("/backtests/lancer")
    def lancer_lab(request: Request, csrf: str = Form("")):
        if (r := exiger(request)):
            return r
        from urllib.parse import quote
        from ..agents.lab_run import executer_lab_local
        if not verifier_jeton(request, csrf):
            return RedirectResponse("/backtests?msg=Formulaire+expir%C3%A9", status_code=303)
        try:
            res = executer_lab_local(moteur, regles_loader(), cal, horloge)
            msg = f"Lab terminé : {len(res['resume'])} combinaisons testées."
            if res["exclus"]:
                msg += f" Valeurs écartées (sauts impossibles) : {', '.join(res['exclus'])}."
        except ValueError as e:
            msg = f"Lab impossible : {e}"
        return RedirectResponse(f"/backtests?msg={quote(msg)}", status_code=303)

    # --- backtests ---------------------------------------------------------------
    @app.get("/backtests", response_class=HTMLResponse)
    def page_backtests(request: Request, msg: str = ""):
        if (r := exiger(request)):
            return r
        import json
        with moteur.connect() as c:
            dernier = c.execute(select(backtests.c.lot).order_by(backtests.c.id.desc()).limit(1)).scalar()
            lignes = [dict(x) for x in c.execute(select(backtests).where(backtests.c.lot == dernier)
                                                  .order_by(backtests.c.id)).mappings()] if dernier else []
        combis: dict[str, dict] = {}
        for l in lignes:
            l["m"] = json.loads(l["metriques"])
            c_ = combis.setdefault(l["combinaison"], {"nom": l["combinaison"], "alertes": json.loads(l["alertes"] or "[]")})
            c_[l["periode"]] = l
        return page(request, "backtests.html", combis=list(combis.values()),
                    hypotheses=json.loads(lignes[0]["hypotheses"]) if lignes else [], msg=msg,
                    entete=lignes[0] if lignes else None)

    return app
# Démarrage : .venv/bin/uvicorn app.web.main:create_app --factory --port 8000

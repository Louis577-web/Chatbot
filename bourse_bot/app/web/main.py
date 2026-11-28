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

from fastapi import FastAPI, Form, Request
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
    return s.replace(",", " ").replace(".", ",") + " MAD"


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
                    nb_points=len(courbe), masi=vues.comparaison_masi(moteur, debut) if debut else None,
                    agents=vues.etat_agents(moteur, maintenant, regles["surveillance"]["alerte_silence_agent_minutes"]),
                    disponible=pf.cash_disponible(aujourd_hui), positions=lignes_pos)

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

    # --- backtests ---------------------------------------------------------------
    @app.get("/backtests", response_class=HTMLResponse)
    def page_backtests(request: Request):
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
                    hypotheses=json.loads(lignes[0]["hypotheses"]) if lignes else [],
                    entete=lignes[0] if lignes else None)

    return app
# Démarrage : .venv/bin/uvicorn app.web.main:create_app --factory --port 8000

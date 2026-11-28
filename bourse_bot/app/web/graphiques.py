"""Graphique de la courbe de valeur en SVG, généré côté serveur (aucun script externe)."""
from __future__ import annotations

from html import escape

from ..vues import Point


def svg_courbe(points: list[Point], largeur: int = 640, hauteur: int = 200) -> str:
    pts = [p for p in points if p.valeur is not None]
    if len(pts) < 2:
        return ""
    vals = [p.valeur for p in pts]
    vmin, vmax = min(vals), max(vals)
    if vmax == vmin:
        vmin, vmax = vmin - 1, vmax + 1
    m = 8
    def x(i): return m + i * (largeur - 2 * m) / (len(pts) - 1)
    def y(v): return m + (vmax - v) * (hauteur - 2 * m) / (vmax - vmin)
    ligne = " ".join(f"{x(i):.1f},{y(p.valeur):.1f}" for i, p in enumerate(pts))
    base = pts[0].apports
    ref = f'<line x1="{m}" x2="{largeur - m}" y1="{y(base):.1f}" y2="{y(base):.1f}" class="ref"/>' \
        if vmin <= base <= vmax else ""
    titre = escape(f"Valeur du portefeuille du {pts[0].jour:%d/%m/%Y} au {pts[-1].jour:%d/%m/%Y}")
    return (f'<svg viewBox="0 0 {largeur} {hauteur}" role="img" aria-label="{titre}" class="courbe">'
            f'<title>{titre}</title>{ref}<polyline points="{ligne}" class="ligne"/></svg>')

"""Layered diagrams (knowledge graph, lineage) drawn as inline SVG, in the same style as the HTML dashboard.

Layout comes from dashboard/web/graph.py. This module only turns it into SVG markup (shown with st.markdown). Every text is
escaped; colours of text and edges come from theme.css (.tt-graph), so the diagram follows light and dark mode.
"""
from __future__ import annotations

import html

import streamlit as st

from dashboard.web.graph import Graph, layout

__all__ = ["Graph", "show", "svg"]


def _a(v) -> str:
    return html.escape(str(v), quote=True)


def svg(g: Graph, alt: str) -> str:
    """The diagram as an HTML fragment: a horizontally scrollable box holding one SVG."""
    d = layout(g)
    w, h = d["width"], d["height"]
    out = [f'<div class="tt-graph"><svg viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" '
           f'aria-label="{_a(alt)}"><defs><marker id="tt-arr" viewBox="0 0 10 10" refX="9" refY="5" '
           'markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path class="tt-head" d="M0 0L10 5L0 10z"/>'
           '</marker></defs>']
    for e in d["edges"]:
        cls = ' class="dash"' if e["dashed"] else ""
        out.append(f'<path{cls} d="{_a(e["d"])}" marker-end="url(#tt-arr)"/>')
    for e in d["edges"]:
        if e["label"]:
            out.append(f'<text class="elabel" x="{e["lx"]}" y="{e["ly"] - 3}" text-anchor="middle">'
                       f'{html.escape(e["label"])}</text>')
    for n in d["nodes"]:
        out.append(f'<rect x="{n["x"]}" y="{n["y"]}" width="{n["w"]}" height="{n["h"]}" rx="8" '
                   f'style="fill:{_a(n["fill"])};stroke:{_a(n["stroke"])};stroke-width:1.2"/>')
        style = f' style="fill:{_a(n["color"])};font-weight:600"' if n["color"] else ""
        for i, line in enumerate(n["lines"]):
            y = round(n["y"] + 9 + 15 * (i + 0.75), 1)
            out.append(f'<text x="{round(n["x"] + n["w"] / 2, 1)}" y="{y}" text-anchor="middle"{style}>'
                       f'{html.escape(line)}</text>')
    out.append("</svg></div>")
    return "".join(out)


def show(g: Graph, alt: str) -> None:
    """Draw the diagram on the page. st.html strips inline SVG, so this goes through st.markdown; the markup is built
    here from escaped text only, never from raw user input."""
    st.markdown(svg(g, alt), unsafe_allow_html=True)

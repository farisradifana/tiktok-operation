"""Reusable page pieces: header, KPI tile, card, chart, table, states. No SQL, no business rules."""
from __future__ import annotations

import re
import threading
from contextlib import contextmanager
from datetime import date

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard.components.tables import aligned, static_table  # noqa: F401  (shared with the HTML dashboard)
from dashboard.filters import Filters
from dashboard.metrics.catalog import metric
from dashboard.metrics.logic import delta, fmt, label
from dashboard.queries.loaders import DataUnavailable, load, load_by

PLOTLY_CONFIG = {"displayModeBar": False, "displaylogo": False, "scrollZoom": False}

# Per-run state of the card being drawn: keys for the CSS hooks and whether a card leads with a table.
_run = threading.local()


def reset_keys() -> None:
    """Start of every script run (app.py): restart the card counter so card keys stay stable across reruns."""
    _run.n = 0
    _run.stack = []


def _card_key(title: str) -> str:
    _run.n = getattr(_run, "n", 0) + 1
    return f"card_{re.sub(r'[^a-z0-9]+', '_', title.lower()).strip('_')[:40]}_{_run.n}"


def filters() -> Filters:
    return st.session_state["filters"]


def _d(x: date) -> str:
    return f"{x.day} {x:%b %Y}"


def header(title: str, question: str, f: Filters, *, compare: bool = True) -> None:
    """Sticky glass top bar: page title left, period and active filters right (theme.css .st-key-tt_topbar)."""
    bits = [f"{_d(f.start)} – {_d(f.end)}"]
    if compare and f.comparable:
        bits.append(f.compare_label)
    bits += [b if b == f.seller or b[:1].isdigit() else label(b) for b in f.active()]
    with st.container(key="tt_topbar", horizontal=True, vertical_alignment="center", gap="medium"):
        st.title(title, help=question, anchor=False, width="content")
        st.caption(" · ".join(bits), width="stretch", text_alignment="right")


def unavailable() -> None:
    st.error("The read-only database did not answer. Retry in a moment.", title="Data unavailable",
             icon=":material/cloud_off:")
    st.stop()


def data(name: str, f: Filters, **extra) -> pd.DataFrame:
    """Load a named query or stop the page with the error state."""
    try:
        return load(name, f, **extra)
    except DataUnavailable:
        unavailable()
        raise  # unreachable; st.stop() raises


def data_by(name: str, **params) -> pd.DataFrame:
    try:
        return load_by(name, **params)
    except DataUnavailable:
        unavailable()
        raise


def row(name: str, f: Filters, **extra) -> dict:
    df = data(name, f, **extra)
    return df.iloc[0].to_dict() if not df.empty else {}


def kpi(key: str, cur, prev=None, *, label: str | None = None, value: str | None = None, f: Filters | None = None,
        compare: str | None = None, show_delta: bool = True) -> None:
    """KPI tile from the metric catalog: name, tooltip definition, value, delta coloured by direction."""
    m = metric(key)
    show_delta = show_delta and prev is not None and (f is None or f.comparable)
    d = delta(cur, prev, m.unit, compare or (f.compare_label if f else "")) if show_delta else None
    kwargs = {}
    if d is not None and d.value is not None:
        kwargs = dict(delta=d.value, delta_color="off" if d.neutral else m.delta_color,
                      delta_arrow="off" if d.neutral else "auto", delta_description=d.note or None)
    st.metric(label or m.name, value if value is not None else fmt(cur, m.unit), help=m.help, border=True,
              height="stretch", **kwargs)


@contextmanager
def card(title: str, help: str | None = None, *, key: str | None = None, height: int | str = "stretch",
         caption: str | None = None):
    """Bordered card with a 17 px title. A card whose first content is a table centres its title and caption
    (table rule of the design brief); chart cards keep the title left. The title slot is filled after the body,
    once it is known what the card leads with. Height "stretch" makes the cards of one st.columns row equally tall;
    a full-width card still sizes to its content."""
    with st.container(border=True, key=key or _card_key(title), height=height):
        slot = st.empty()
        info = {"lead": None}
        stack = getattr(_run, "stack", None)
        if stack is None:
            stack = _run.stack = []
        stack.append(info)
        try:
            yield
        finally:
            stack.pop()
            centre = "center" if info["lead"] == "table" else "left"
            with slot.container(gap=None):
                st.markdown(f"### {title}", help=help, anchors=False, text_alignment=centre)
                if caption:
                    st.caption(caption, text_alignment=centre)


def _lead(kind: str) -> None:
    stack = getattr(_run, "stack", None)
    if stack and stack[-1]["lead"] is None:
        stack[-1]["lead"] = kind


def chart(fig: go.Figure, alt: str, key: str, *, select: bool = False, mode: str = "points"):
    """Plotly chart with the shared config; returns the selection event when select=True. Height "stretch": the chart
    keeps its figure height as a minimum and grows to fill a card stretched to its row neighbour, so paired cards
    end without an empty band under the shorter chart."""
    _lead("chart")
    if select:
        return st.plotly_chart(fig, theme="streamlit", config=PLOTLY_CONFIG, key=key, alt=alt, on_select="rerun",
                               selection_mode=mode, height="stretch")
    st.plotly_chart(fig, theme="streamlit", config=PLOTLY_CONFIG, key=key, alt=alt, height="stretch")
    return None


def picked(event, field: str = "y"):
    """First selected point's field from a plotly selection event, or None."""
    try:
        pts = event.selection.points
    except AttributeError:
        return None
    return pts[0].get(field) if pts else None


def empty(text: str = "No data for these filters", icon: str = ":material/inbox:") -> None:
    st.caption(f"{icon} {text}")


# Selectable static table (CCv2, inline): the same HTML as static_table, with clickable rows. Picking a row stores its
# position in st.session_state[key]["row"]; clicking it again clears the selection. The HTML is built and escaped in
# Python (static_table); the script only toggles classes and reports the row position (user request, 2026-12-14).
_SELECT_JS = """
export default function (component) {
  const { data, parentElement, setStateValue } = component
  const root = parentElement.querySelector(".tt-select")
  if (!root) return
  if (root.dataset.html !== data.html) {
    root.innerHTML = data.html
    root.dataset.html = data.html
  }
  const rows = [...root.querySelectorAll("tbody tr")]
  const sel = data.selected
  rows.forEach((tr, i) => {
    tr.tabIndex = 0
    tr.setAttribute("aria-selected", i === sel ? "true" : "false")
    tr.classList.toggle("tt-picked", i === sel)
    const pick = () => setStateValue("row", i === sel ? null : i)
    tr.onclick = pick
    tr.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick() } }
  })
}
"""
_SELECT_TABLE = st.components.v2.component("tt_select_table", html='<div class="tt-select"></div>', js=_SELECT_JS,
                                           isolate_styles=False)


class _Picked:
    """Same shape as st.dataframe's selection event, so selected_row() works for both."""

    def __init__(self, rows: list[int]):
        self.selection = type("Selection", (), {"rows": rows})()


def _select_table(df: pd.DataFrame, config: dict, *, alt: str, key: str, order: list[str] | None,
                  height: int | str) -> _Picked:
    state = st.session_state.get(key) or {}
    row = state.get("row") if hasattr(state, "get") else None
    row = row if isinstance(row, int) and 0 <= row < len(df) else None
    markup = static_table(df, config, alt=alt + " Select a row to see its details.", order=order, height=height)
    _SELECT_TABLE(data={"html": markup, "selected": row}, key=key, default={"row": None},
                  on_row_change=lambda: None)
    return _Picked([] if row is None else [row])


def selected_row(event, df: pd.DataFrame) -> dict | None:
    try:
        rows = event.selection.rows
    except AttributeError:
        return None
    return df.iloc[rows[0]].to_dict() if rows and rows[0] < len(df) else None

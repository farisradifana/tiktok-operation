"""View model of the HTML dashboard: pages are lists of blocks that app.js draws.

A page builder (dashboard/web/pages/*.py) reads data, then describes the page with these classes: KPI rows, rows
of cards, and card elements (Plotly figures, static tables, empty states, small metric tiles, graphs, controls).
Text travels as plain strings and app.js writes it with textContent; the only HTML is the table markup, which
dashboard/components/tables.py builds with every value escaped.
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from dashboard.components.tables import aligned, static_table
from dashboard.filters import Filters
from dashboard.metrics.catalog import metric
from dashboard.metrics.logic import delta, fmt, label
from dashboard.queries.db import DataUnavailable

# ---- request context -------------------------------------------------------------------------------------------


class Ctx:
    """What one page build may use: the filters, page parameters and the read-only store."""

    def __init__(self, store, f: Filters, args: dict | None = None, headers=None):
        self.store, self.f, self.args, self.headers = store, f, dict(args or {}), headers

    def data(self, name: str, **extra) -> pd.DataFrame:
        return self.store.query(name, {**self.f.params(), **extra})

    def data_by(self, name: str, **params) -> pd.DataFrame:
        return self.store.query(name, params)

    def row(self, name: str, **extra) -> dict:
        df = self.data(name, **extra)
        return df.iloc[0].to_dict() if not df.empty else {}


# ---- JSON-safe values --------------------------------------------------------------------------------------------


def clean(v):
    """numpy, pandas and date values to plain JSON values; NaN and NaT become None."""
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, np.ndarray):
        return [clean(x) for x in v.tolist()]
    if v is None or v is pd.NaT:
        return None
    if isinstance(v, (np.bool_, bool)):
        return bool(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (float, np.floating)):
        f = float(v)
        return None if math.isnan(f) or math.isinf(f) else f
    if isinstance(v, pd.Timestamp):
        return v.isoformat()
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def records(df: pd.DataFrame, cols: list[str] | None = None) -> list[dict]:
    d = df[[c for c in (cols or list(df.columns)) if c in df.columns]]
    return [clean(r) for r in d.to_dict("records")]


# ---- KPI tiles ---------------------------------------------------------------------------------------------------


def kpi(key: str, cur, prev=None, *, name: str | None = None, value: str | None = None, f: Filters | None = None,
        compare: str | None = None, show_delta: bool = True) -> dict:
    """KPI tile from the metric catalog: name, tooltip definition, value, delta coloured by direction."""
    m = metric(key)
    out = {"name": name or m.name, "value": value if value is not None else fmt(cur, m.unit), "help": m.help}
    if show_delta and prev is not None and (f is None or f.comparable):
        d = delta(cur, prev, m.unit, compare or (f.compare_label if f else ""))
        if d.value is not None:
            text = d.value if isinstance(d.value, str) else "0"
            tone = "neutral" if d.neutral or text == "0" or m.delta_color == "off" else (
                ("good" if text.startswith("+") else "bad") if m.delta_color == "normal"
                else ("bad" if text.startswith("+") else "good"))
            out["delta"] = {"text": text, "tone": tone, "note": d.note or "",
                            "arrow": "" if d.neutral or text == "0" else ("up" if text.startswith("+") else "down")}
    return out


def tile(name: str, value: str, help: str | None = None) -> dict:
    """KPI tile that is not in the metric catalog (Human review, Workflow performance)."""
    return {"name": name, "value": value, "help": help}


# ---- card elements -----------------------------------------------------------------------------------------------


def figure(fig: go.Figure, alt: str, *, click: dict | None = None) -> dict:
    """A Plotly figure as JSON. click: what a bar click does, {"filter": param} or {"drill": name, "slot": id}."""
    spec = json.loads(fig.to_json())
    h = spec.get("layout", {}).get("height") or 300
    out = {"kind": "figure", "fig": {"data": spec.get("data", []), "layout": spec.get("layout", {})}, "alt": alt,
           "height": h}
    if click:
        out["click"] = click
    return out


def table(df: pd.DataFrame, alt: str, *, config: dict | None = None, order: list[str] | None = None,
          height: int | str = "auto", select: dict | None = None, keys: list[str] | None = None) -> dict:
    """Static table (escaped HTML). select: a row click opens {"drill": name, "slot": id} or {"form": "review"};
    keys: the row fields sent with the click (only those leave the server)."""
    cfg = aligned(df, config)
    hint = " Select a row to see its details." if select else ""
    out = {"kind": "table", "html": static_table(df, cfg, alt=alt + hint, order=order, height=height), "alt": alt}
    if select:
        out["select"] = select
        out["rows"] = records(df, keys)
    return out


def empty(text: str = "No data for these filters", icon: str = "inbox") -> dict:
    return {"kind": "empty", "text": text, "icon": icon}


def note(text: str, *, strong: str | None = None) -> dict:
    """A one-line caption; `strong` is shown bold in front of it."""
    return {"kind": "note", "text": text, "strong": strong}


def error(title: str, text: str) -> dict:
    return {"kind": "error", "title": title, "text": text}


def tiles(items: list[dict], cols: int = 3) -> dict:
    return {"kind": "tiles", "items": items, "cols": cols}


def badges(items: list[tuple[str, str]]) -> dict:
    """(text, tone) pairs; tone: red | orange | gray."""
    return {"kind": "badges", "items": [{"text": t, "tone": tone} for t, tone in items]}


def cols(*parts: list[dict], widths: list[int] | None = None) -> dict:
    return {"kind": "cols", "widths": widths or [1] * len(parts), "items": list(parts)}


def slot(id_: str) -> dict:
    """Empty place a drill-down fills."""
    return {"kind": "slot", "id": id_}


def button(text: str, *, set_filter: dict) -> dict:
    return {"kind": "button", "text": text, "set": set_filter}


def control(param: str, kind: str, options: list[tuple[str, str]] | None, value: str, *, name: str,
            hidden_label: bool = False, help: str | None = None, max_chars: int | None = None) -> dict:
    """A page parameter the reader changes (segmented, select or text); the page reloads with the new value."""
    return {"kind": "control", "param": param, "type": kind, "options": [list(o) for o in options or []],
            "value": value, "name": name, "hidden_label": hidden_label, "help": help, "max_chars": max_chars}


def code(text_: str, language: str = "sql", *, title: str = "Generated SQL") -> dict:
    return {"kind": "code", "text": text_, "language": language, "title": title}


# ---- containers --------------------------------------------------------------------------------------------------


class Card:
    """Bordered card with a title, a help tooltip and elements. A card that leads with a table centres its title."""

    def __init__(self, title: str, help: str | None = None, *, caption: str | None = None, id: str | None = None):
        self.title, self.help, self.caption, self.id = title, help, caption, id
        self.body: list[dict] = []

    def add(self, *els: dict) -> Card:
        self.body.extend(e for e in els if e)
        return self

    def to_dict(self) -> dict:
        def kinds(els):
            for e in els:
                if e["kind"] == "cols":
                    for part in e["items"]:
                        yield from kinds(part)
                else:
                    yield e["kind"]
        lead = next((k for k in kinds(self.body) if k in ("figure", "table", "graph")), None)
        return {"kind": "card", "title": self.title, "help": self.help, "caption": self.caption, "id": self.id,
                "centre": lead == "table", "body": self.body}


class Page:
    def __init__(self, title: str, question: str, f: Filters, *, compare: bool = True):
        self.title, self.question = title, question
        bits = [f"{_d(f.start)} – {_d(f.end)}"]
        if compare and f.comparable:
            bits.append(f.compare_label)
        bits += [b if b == f.seller or b[:1].isdigit() else label(b) for b in f.active()]
        self.caption = " · ".join(bits)
        self.blocks: list[dict] = []

    def kpis(self, items: list[dict], cols: int) -> None:
        self.blocks.append({"kind": "kpis", "cols": cols, "items": items})

    def add(self, *items: Card | dict) -> None:
        for it in items:
            self.blocks.append(it.to_dict() if isinstance(it, Card) else it)

    def row(self, *cards: Card, widths: list[int] | None = None) -> None:
        self.blocks.append({"kind": "row", "widths": widths or [1] * len(cards),
                            "items": [c.to_dict() for c in cards]})

    def to_dict(self) -> dict:
        return {"title": self.title, "question": self.question, "caption": self.caption, "blocks": self.blocks}


def _d(x: date) -> str:
    return f"{x.day} {x:%b %Y}"


__all__ = ["Card", "Ctx", "DataUnavailable", "Page", "badges", "button", "clean", "code", "cols", "control",
           "empty", "error", "figure", "kpi", "note", "records", "slot", "table", "tile", "tiles"]

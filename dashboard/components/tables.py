"""Static HTML tables and column specs, without Streamlit: shared by the Streamlit pages and the HTML dashboard.

Column specs have the same shape as st.column_config dicts ({"label", "help", "width", "alignment",
"type_config": {"type", "format", ...}}), so both front ends read one table definition. Every cell value is
HTML-escaped here; only widths, alignment classes and bar shares computed here go into markup.
"""
from __future__ import annotations

import html
import re

import pandas as pd

# ---- column specs (st.column_config shapes) ---------------------------------------------------------------------


def _spec(label: str, kind: str | None = None, *, help: str | None = None, width: str | int | None = None,
          alignment: str | None = None, **type_config) -> dict:
    out = {"label": label, "help": help, "width": width, "alignment": alignment}
    if kind:
        out["type_config"] = {"type": kind, **type_config}
    return out


def text(label: str, *, help: str | None = None, width: str | int | None = None) -> dict:
    return _spec(label, "text", help=help, width=width)


def number(label: str, *, format: str | None = None, help: str | None = None) -> dict:
    return _spec(label, "number", help=help, format=format)


def progress(label: str, *, min_value: float = 0, max_value: float = 100, format: str | None = None,
             help: str | None = None) -> dict:
    return _spec(label, "progress", help=help, format=format, min_value=min_value, max_value=max_value)


def check(label: str, *, help: str | None = None) -> dict:
    return _spec(label, "checkbox", help=help)


def datetime(label: str, *, format: str = "D MMM YYYY HH:mm", help: str | None = None) -> dict:
    return _spec(label, "datetime", help=help, format=format)


def date(label: str, *, format: str = "D MMM YYYY", help: str | None = None) -> dict:
    return _spec(label, "date", help=help, format=format)


# ---- alignment -----------------------------------------------------------------------------------------------------

# Table alignment (design brief): centre short codes, statuses, dates, counts, rates and flags; left-align names and
# free text; right-align money and large magnitudes. Header alignment follows the column's own alignment.
_LEFT = re.compile(r"(name|title|description|desc|note|notes|reason|summary|url|link|text|question|answer|rule|"
                   r"definition|formula|owner|source|evidence|comment|message|policy_text|detail)", re.I)
_RIGHT = re.compile(r"(amount|gmv|revenue|value_usd|usd|price|cost|spend|sales|bytes|size)", re.I)


def _alignment(col: str, s: pd.Series, cfg) -> str:
    kind = cfg.get("type_config", {}).get("type") if isinstance(cfg, dict) else None
    if kind in ("progress", "checkbox", "date", "datetime", "time"):
        return "center"
    if _RIGHT.search(col):
        return "right"
    if pd.api.types.is_bool_dtype(s) or pd.api.types.is_datetime64_any_dtype(s):
        return "center"
    if pd.api.types.is_numeric_dtype(s):
        big = pd.to_numeric(s, errors="coerce").abs().max()
        return "right" if pd.notna(big) and big >= 100_000 else "center"
    if _LEFT.search(col):
        return "left"
    txt = s.dropna().astype(str)
    return "center" if txt.empty or txt.str.len().max() <= 12 else "left"


def aligned(df: pd.DataFrame, config: dict | None) -> dict:
    """Column config with an alignment for every shown column; an explicit alignment in config wins.
    A plain string is a label; None hides the column."""
    out = dict(config or {})
    for col in df.columns:
        cfg = out.get(col)
        if cfg is None and col in out:
            continue  # column hidden on purpose
        if isinstance(cfg, str):
            cfg = {"label": cfg}
        cfg = dict(cfg) if isinstance(cfg, dict) else {}
        if cfg.get("alignment") is None:
            cfg["alignment"] = _alignment(col, df[col], cfg)
        out[col] = cfg
    return out


# ---- cells ---------------------------------------------------------------------------------------------------------

# Moment.js tokens used in DatetimeColumn/DateColumn formats -> strftime. Day is unpadded, so it is filled in by hand.
_MOMENT = (("YYYY", "%Y"), ("MMM", "%b"), ("HH", "%H"), ("mm", "%M"), ("ss", "%S"))


def _cell(v, cfg: dict) -> str:
    """One formatted, HTML-escaped cell. Missing values show an em dash, never a fake 0."""
    tc = cfg.get("type_config") or {}
    kind, f = tc.get("type"), tc.get("format")
    if kind == "checkbox":
        return '<span class="tt-check">✓</span>' if v is True or v == 1 else '<span class="tt-none">—</span>'
    if v is None or (not isinstance(v, (list, dict)) and pd.isna(v)):
        return '<span class="tt-none">—</span>'
    if kind in ("date", "datetime") and f:
        t = pd.Timestamp(v)
        out = f
        for a, b in _MOMENT:
            out = out.replace(a, b)
        return html.escape(t.strftime(out.replace("D", str(t.day))))
    if kind == "progress":
        lo, hi = tc.get("min_value") or 0, tc.get("max_value") or 100
        share = min(max((float(v) - lo) / ((hi - lo) or 1), 0.0), 1.0)
        txt = f"{float(v):.0%}" if f == "percent" else _number(v, f)
        return (f'<span class="tt-bar"><span style="width:{share * 100:.1f}%"></span></span>'
                f'<span class="tt-bar-v">{html.escape(txt)}</span>')
    if pd.api.types.is_bool(v):
        return "Yes" if v else "No"
    if kind == "number" or pd.api.types.is_number(v):  # numpy ints are not Python ints
        try:
            return html.escape(_number(v, f))
        except (TypeError, ValueError):
            pass
    if isinstance(v, (list, tuple)):
        return html.escape(", ".join(str(x) for x in v))
    return html.escape(str(v))


def _number(v, f: str | None) -> str:
    x = float(v)
    if f == "percent":
        return f"{x:.1%}"
    if f and f.startswith("%"):
        return f % (int(round(x)) if f.endswith("d") else x)
    return f"{int(x):,}" if x.is_integer() else f"{x:,.2f}".rstrip("0").rstrip(".")


def static_table(df: pd.DataFrame, config: dict, *, alt: str, order: list[str] | None = None,
                 height: int | str = "auto") -> str:
    """HTML table with centred column titles, cells aligned like the interactive tables and a sticky header.

    Every value is HTML-escaped; only the bar width, alignment and min-width (all computed here) go into markup.
    """
    cols = [c for c in (order or list(df.columns)) if c in df.columns and not (c in config and config[c] is None)]
    widths = {"small": 80, "medium": 160, "large": 320}
    head, cfgs = [], []
    for c in cols:
        cfg = config.get(c) or {}
        cfgs.append(cfg)
        lab = html.escape(str(cfg.get("label") or c))
        tip = f' title="{html.escape(cfg["help"])}"' if cfg.get("help") else ""
        w = widths.get(cfg.get("width")) if isinstance(cfg.get("width"), str) else cfg.get("width")
        mw = f' style="min-width:{int(w)}px"' if isinstance(w, int) else ""
        head.append(f"<th{tip}{mw}>{lab}</th>")
    rows = []
    for rec in df[cols].itertuples(index=False, name=None):
        tds = []
        for v, cfg in zip(rec, cfgs, strict=True):
            cls = f'tt-{cfg.get("alignment") or "left"}' + (" tt-wrap" if cfg.get("width") == "large" else "")
            long = isinstance(v, str) and len(v) > 40  # clipped to one line: the full text shows on hover
            tip = f' title="{html.escape(v)}"' if long else ""
            tds.append(f'<td class="{cls}"{tip}>{_cell(v, cfg)}</td>')
        rows.append("<tr>" + "".join(tds) + "</tr>")
    cap = f'<caption class="tt-sr">{html.escape(alt)}</caption>'
    box = f"max-height:{int(height)}px" if isinstance(height, int) else "max-height:none"
    return (f'<div class="tt-table" style="{box}"><table>{cap}<thead><tr>{"".join(head)}</tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>')

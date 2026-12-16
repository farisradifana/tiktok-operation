"""Plotly figure builders. Every builder returns a styled go.Figure; pages pass it to ui.chart().

Encoding choices (docs/DASHBOARD.md): length/position for quantities, horizontal bars sorted by value for
categories, heatmaps only for two categorical dimensions, lines for rates over time. Accent for volume, grey
for secondary series, warm colours only where a value crosses a problem rule. No dual axes.
"""
from __future__ import annotations

from typing import Iterable, Sequence

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from dashboard.metrics.logic import label
from dashboard.styles import tokens as tk


def style(fig: go.Figure, height: int = 300, legend: bool = True) -> go.Figure:
    """Shared chart chrome: horizontal 1 px gridlines only, 12 px muted axis labels, no axis titles, legend pills top
    right, a glass tooltip with 10 px radius (radius and blur come from dashboard/styles/theme.css)."""
    fig.update_layout(
        height=height, margin=dict(l=4, r=8, t=34 if legend else 8, b=4),
        showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1, title_text="",
                    font=dict(size=12), bgcolor="rgba(0,0,0,0)", itemsizing="constant"),
        hoverlabel=dict(bgcolor=tk.TIP, font_color="#ffffff", bordercolor="rgba(255,255,255,0.12)", font_size=13),
        bargap=0.32, font=dict(size=12), hovermode="closest",
        # Transparent: the chart sits on the card surface, not in a darker box of its own.
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
    )
    fig.update_xaxes(showgrid=False, zeroline=False, title_text="", ticks="", showline=False,
                     tickfont=dict(size=12))
    ygrid = fig.layout.yaxis.showgrid is not False  # categorical axes (heatmaps, bar lists) keep their grid off
    fig.update_yaxes(showgrid=ygrid, gridcolor=tk.GRID, gridwidth=1, zeroline=False, title_text="", ticks="",
                     showline=False, tickfont=dict(size=12))
    return fig


LOG_TICKS = (0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000)


def log_axis(fig: go.Figure, axis: str = "x", unit: str = "") -> go.Figure:
    """Log axis with 1-2-5 ticks written out in full (2, 5, 10, 20, 50, 100), instead of Plotly's minor "2 5" labels
    that repeat in every decade and read as wrong numbers. The unit goes on the hover only: a suffix on every tick
    made Plotly tilt the labels."""
    text = [f"{v:g}" for v in LOG_TICKS]
    getattr(fig, f"update_{axis}axes")(type="log", tickmode="array", tickvals=list(LOG_TICKS), ticktext=text,
                                        tickangle=0, showgrid=True, gridcolor=tk.GRID)
    return fig


def area_fill(color: str) -> dict:
    """Vertical area gradient: the series colour at 18% opacity fading to 0%."""
    h = color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return dict(type="vertical", colorscale=[[0, f"rgba({r},{g},{b},0)"], [1, f"rgba({r},{g},{b},0.18)"]])


def bar_h(df: pd.DataFrame, cat: str, val: str, *, colors: Sequence[str] | str = tk.ACCENT, text: Sequence[str] | None = None,
          hover: str = "%{y}: %{x:,}", height: int | None = None, sort: bool = True, labels: bool = True,
          customdata=None) -> go.Figure:
    d = df.sort_values(val, ascending=True) if sort else df.iloc[::-1]
    if not isinstance(colors, str):
        colors = list(pd.Series(list(colors), index=df.index).loc[d.index])
    if text is not None:
        text = list(pd.Series(list(text), index=df.index).loc[d.index])
    y = [label(c) for c in d[cat]] if labels else d[cat]
    fig = go.Figure(go.Bar(x=d[val], y=y, orientation="h", marker_color=colors, text=text, textposition="outside",
                           cliponaxis=False, hovertemplate=hover + "<extra></extra>", customdata=customdata))
    fig.update_xaxes(showticklabels=text is None)
    if text is not None and len(d):
        # Reserve room right of the longest bar for its outside label, so labels never clip at the card edge.
        longest = max(len(str(t)) for t in text)
        vmax = float(pd.to_numeric(d[val], errors="coerce").max() or 0)
        if vmax > 0:
            fig.update_xaxes(range=[0, vmax * (1 + min(1.4, 0.06 * longest + 0.12))])  # short labels need room too
    fig.update_yaxes(showgrid=False, type="category")  # "1", "2" buckets read as labels, not a 0.5-step axis
    return style(fig, height or max(180, 30 * len(d) + 40), legend=False)


def stacked(df: pd.DataFrame, x: str, series: Iterable[tuple[str, str, str]], *, partial: Sequence[bool] | None = None,
            height: int = 300, horizontal: bool = False, pct: bool = False) -> go.Figure:
    """Stacked bars; series = (column, legend label, colour). Partial buckets are drawn at half opacity."""
    fig = go.Figure()
    op = [0.45 if p else 1.0 for p in partial] if partial is not None else None
    fmt = "%{y:.1%}" if pct else "%{y:,}"
    for col, name, color in series:
        if horizontal:
            fig.add_bar(y=df[x], x=df[col], name=name, marker_color=color, orientation="h",
                        hovertemplate=f"%{{y}} · {name}: %{{x:,}}<extra></extra>")
        else:
            fig.add_bar(x=df[x], y=df[col], name=name, marker=dict(color=color, opacity=op),
                        hovertemplate=f"%{{x|%d %b %Y}} · {name}: {fmt}<extra></extra>")
    fig.update_layout(barmode="stack")
    if pct:
        fig.update_yaxes(tickformat=".0%")
    return style(fig, height)


def lines(df: pd.DataFrame, x: str, series: Iterable[tuple[str, str, str]], *, partial: Sequence[bool] | None = None,
          height: int = 280, fmt: str = ".1%", target: float | None = None, target_label: str = "", area: bool = False) -> go.Figure:
    """Line per series; the last segment is dashed when the last bucket is partial. area=True adds the 18%-to-0%
    gradient fill (single-series charts only, so fills never stack)."""
    fig = go.Figure()
    cut = len(df) - 1 if partial is not None and len(df) > 1 and partial[-1] else None
    for col, name, color in series:
        ht = f"%{{x|%d %b %Y}} · {name}: %{{y:{fmt}}}<extra></extra>"
        if cut is None:
            fig.add_scatter(x=df[x], y=df[col], name=name, mode="lines+markers", line=dict(color=color, width=2),
                            marker=dict(size=5), hovertemplate=ht,
                            **(dict(fill="tozeroy", fillgradient=area_fill(color)) if area else {}))
        else:
            fig.add_scatter(x=df[x][:cut + 1], y=df[col][:cut + 1], name=name, mode="lines+markers",
                            line=dict(color=color, width=2), marker=dict(size=5), hovertemplate=ht, legendgroup=name)
            fig.add_scatter(x=df[x][cut - 1 if cut else 0:], y=df[col][cut - 1 if cut else 0:], name=f"{name} (partial)",
                            mode="lines", line=dict(color=color, width=2, dash="dot"), hoverinfo="skip",
                            legendgroup=name, showlegend=False)
    if target is not None:
        fig.add_hline(y=target, line=dict(color=tk.GREY, width=1, dash="dash"), annotation_text=target_label,
                      annotation_position="top left", annotation_font_color=tk.GREY, annotation_font_size=11)
    fig.update_yaxes(tickformat=fmt.replace(".1%", ".0%"), rangemode="tozero")
    return style(fig, height)


def heatmap(pivot: pd.DataFrame, *, scale=tk.SEQ, fmt: str = ",", height: int | None = None,
            hover: str = "%{y} · %{x}: %{z:,}", xlabels: Sequence[str] | None = None, root: bool = False) -> go.Figure:
    """Heatmap of a pivot. xlabels replaces the column labels on the axis (e.g. country codes); hover can show the
    full column name as %{customdata}. root=True colours by the square root of the value on a pink ramp that starts
    above zero: one very large cell no longer leaves the rest near-blank, small counts still read lighter than large
    ones, and only a true zero stays uncoloured. Cell text and hover keep the real values."""
    z = pivot.values
    text = [[("" if pd.isna(v) else format(v, fmt)) for v in row] for row in z]
    full = [label(c) for c in pivot.columns]
    xs = list(xlabels) if xlabels is not None else full
    custom = [full for _ in range(len(pivot.index))]
    if root:
        z = np.sqrt(pivot.astype(float).clip(lower=0).values)
        hover = hover.replace("%{z:,}", "%{text}")
        scale = tk.SEQ_STEPS
    fig = go.Figure(go.Heatmap(z=z, x=xs, y=[label(i) for i in pivot.index], customdata=custom,
                               colorscale=scale, showscale=False, text=text, texttemplate="%{text}", textfont_size=11,
                               hovertemplate=hover + "<extra></extra>", xgap=2, ygap=2))
    if root:
        fig.update_traces(zmin=0)  # the ramp starts at zero, so the smallest count is never drawn as "nothing"
        # Plotly picks cell text colour from the cell colour without its transparency, which puts dark text on the
        # pale tints in dark mode. The real colour (black in light theme, white in dark) is set in theme.css on
        # .heatmap-label text: Streamlit switches theme in the browser without rerunning Python, so a colour chosen
        # here from st.context.theme goes stale. This value is only the fallback if the stylesheet does not load.
        fig.update_traces(textfont_color="#161823")
    fig.update_yaxes(autorange="reversed", showgrid=False)
    # Long column names ("Beauty & Personal Care") break onto two lines so neighbouring labels never overlap.
    fig.update_xaxes(side="top", tickangle=0, tickmode="array", tickvals=xs, ticktext=[wrap(x) for x in xs])
    return style(fig, height or max(220, 30 * len(pivot) + 60 + (14 if any("<br>" in wrap(x) for x in xs) else 0)),
                 legend=False)


def wrap(text: str, width: int = 10) -> str:
    """Split a label longer than `width` at the space nearest its middle, as a two-line Plotly tick ("<br>")."""
    text = str(text)
    if len(text) <= width or " " not in text:
        return text
    mid = len(text) / 2
    cut = min((i for i, ch in enumerate(text) if ch == " "), key=lambda i: abs(i - mid))
    return text[:cut] + "<br>" + text[cut + 1:]


def histogram(df: pd.DataFrame, x: str, color_col: str, palette: dict, order: Sequence[str], *, bin_size: float = 5,
              height: int = 280) -> go.Figure:
    fig = go.Figure()
    for k in order:
        part = df[df[color_col] == k]
        if part.empty:
            continue
        fig.add_histogram(x=part[x], name=label(k), marker_color=palette[k], xbins=dict(start=0, end=100, size=bin_size),
                          hovertemplate=f"{label(k)} · score %{{x}}: %{{y:,}} sellers<extra></extra>")
    fig.update_layout(barmode="stack", bargap=0.06)
    fig.update_yaxes(type="log", dtick=1)
    return style(fig, height)


def scatter(df: pd.DataFrame, x: str, y: str, *, size: str | None = None, text: str | None = None, color=tk.ACCENT,
            hover: str = "%{x}, %{y}<extra></extra>", xfmt: str = "", yfmt: str = "", height: int = 320) -> go.Figure:
    s = df[size] if size else None
    sizes = (12 + 38 * (s / s.max())) if s is not None and s.max() else 12
    fig = go.Figure(go.Scatter(x=df[x], y=df[y], mode="markers+text" if text else "markers",
                               text=[label(t) for t in df[text]] if text else None, textposition="top center",
                               textfont=dict(size=11), marker=dict(size=sizes, color=color, opacity=0.75,
                                                                   line=dict(width=1, color="#ffffff")),
                               hovertemplate=hover))
    fig.update_xaxes(showgrid=True, gridcolor=tk.GRID, tickformat=xfmt)
    fig.update_yaxes(tickformat=yfmt)
    return style(fig, height, legend=False)


def box_quantiles(df: pd.DataFrame, cat: str, q: str, *, highlight: set | None = None, height: int | None = None,
                  unit: str = "min") -> go.Figure:
    """Precomputed p10/p25/p50/p75/p90 per category as horizontal boxes (whiskers = p10/p90)."""
    fig = go.Figure()
    d = df.sort_values(cat)
    for r in d.itertuples():
        qs = getattr(r, q)
        c = tk.ACCENT if highlight and getattr(r, cat) in highlight else tk.GREY
        fig.add_box(y=[label(getattr(r, cat))], q1=[qs[1]], median=[qs[2]], q3=[qs[3]], lowerfence=[qs[0]],
                    upperfence=[qs[4]], orientation="h", marker_color=c, line_width=1.2, fillcolor=c, opacity=0.55,
                    name=label(getattr(r, cat)), showlegend=False,
                    hovertemplate=(f"{label(getattr(r, cat))}<br>p10 {qs[0]:.0f} · p25 {qs[1]:.0f} · median {qs[2]:.0f}"
                                   f" · p75 {qs[3]:.0f} · p90 {qs[4]:.0f} {unit}<extra></extra>"))
    log_axis(fig, "x", unit)
    return style(fig, height or max(220, 34 * len(d) + 50), legend=False)


def confusion(cm: dict, *, height: int = 240) -> go.Figure:
    z = [[cm["tp"], cm["fn"]], [cm["fp"], cm["tn"]]]
    text = [[f"TP {cm['tp']:,}", f"FN {cm['fn']:,}"], [f"FP {cm['fp']:,}", f"TN {cm['tn']:,}"]]
    colors = [[0.0, "rgba(62, 99, 221, 0.06)"], [1.0, "rgba(62, 99, 221, 0.6)"]]
    fig = go.Figure(go.Heatmap(z=z, x=["Predicted risky", "Predicted normal"], y=["Actually risky", "Actually normal"],
                               text=text, texttemplate="%{text}", colorscale=colors, showscale=False, xgap=3, ygap=3,
                               hovertemplate="%{y} · %{x}: %{z:,}<extra></extra>"))
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(side="top")
    return style(fig, height, legend=False)


def grouped_metrics(df: pd.DataFrame, cat: str, cols: Sequence[tuple[str, str, str]], *, height: int = 260) -> go.Figure:
    """Grouped horizontal bars of rates (0-1) per category, e.g. model metrics."""
    fig = go.Figure()
    for col, name, color in cols:
        fig.add_bar(y=[label(c) for c in df[cat]], x=df[col], name=name, orientation="h", marker_color=color,
                    text=[f"{v:.0%}" for v in df[col]], textposition="outside", cliponaxis=False,
                    hovertemplate=f"%{{y}} · {name}: %{{x:.1%}}<extra></extra>")
    fig.update_layout(barmode="group")
    fig.update_xaxes(range=[0, 1.12], tickformat=".0%", showgrid=True, gridcolor=tk.GRID)
    return style(fig, height)


def sunburst(df: pd.DataFrame, path: Sequence[str], value: str, *, height: int = 380, colors: dict | None = None) -> go.Figure:
    ids, labels_, parents, values, cols = [], [], [], [], []
    top = df.groupby(path[0], as_index=False)[value].sum()
    for r in top.itertuples():
        k = getattr(r, path[0])
        ids.append(str(k))
        labels_.append(label(k))
        parents.append("")
        values.append(getattr(r, value))
        cols.append(tk.ACCENT_SOFT)
    for r in df.itertuples():
        a, b = getattr(r, path[0]), getattr(r, path[1])
        ids.append(f"{a}/{b}")
        labels_.append(label(b))
        parents.append(str(a))
        values.append(getattr(r, value))
        cols.append((colors or {}).get(b, tk.GREY_PALE))
    fig = go.Figure(go.Sunburst(ids=ids, labels=labels_, parents=parents, values=values, branchvalues="total",
                                marker=dict(colors=cols, line=dict(width=1, color="#ffffff")),
                                hovertemplate="%{label}: %{value:,}<extra></extra>", insidetextorientation="radial"))
    fig.update_layout(height=height, margin=dict(l=0, r=0, t=0, b=0))
    return fig

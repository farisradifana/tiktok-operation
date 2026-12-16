"""AI automation performance: is automation reducing manual work without losing accuracy or human control?"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

from dashboard.components import charts as ch
from dashboard.components import tables as col
from dashboard.metrics.logic import compact, label, partial_flags, pct, ratio
from dashboard.styles import tokens as tk
from dashboard.web import view as v


def build(ctx: v.Ctx) -> dict:
    f = ctx.f
    p = v.Page("AI automation", "Is automation reducing manual work without losing accuracy or human control?", f)
    k = ctx.row("AI_KPIS")
    models = ctx.data_by("ACTIVE_MODELS").to_dict("records")
    rf = next((m for m in models if m["model_name"].startswith("random_forest")), {})
    iso = next((m for m in models if m["model_name"].startswith("isolation")), {})
    rf_test = rf.get("metrics", {}).get("test", {})

    auto, auto_prev = ratio(k["ops_automated"], k["ops_events"]), ratio(k["ops_automated_prev"], k["ops_events_prev"])
    man, man_yoy = ratio(k["ops_manual"], k["ops_events"]), ratio(k["ops_manual_yoy"], k["ops_events_yoy"])
    reduction = None if man is None or man_yoy is None else man_yoy - man
    p.kpis([
        v.kpi("automation_rate", auto, auto_prev, f=f),
        v.kpi("manual_reduction", reduction, value=None if reduction is None else f"{reduction * 100:+.1f} pp"),
        v.kpi("ai_precision", ratio(k["ml_confirmed"], k["ml_confirmed"] + k["ml_dismissed"]),
              ratio(k["ml_confirmed_prev"], k["ml_confirmed_prev"] + k["ml_dismissed_prev"]), f=f),
        v.kpi("false_positive_rate", rf_test.get("false_positive_rate")),
        v.kpi("override_rate", ratio(k["overrides"], k["decided"])),
        v.kpi("ai_response_ms", k["avg_latency_ms"]),
        v.kpi("agent_success", ratio(k["runs_ok"], k["runs"])),
    ], cols=4)

    # ---- agent and human-in-the-loop activity --------------------------------------------------------------------------
    ag = ctx.data("AGENT_TREND")
    hl = ctx.data("HITL_TREND")
    a = v.Card("Agent execution trends", help="n8n agent runs logged through the Governance API per period, by status.")
    if ag.empty:
        a.add(v.empty("No agent runs logged in the period", "hub"))
    else:
        pv = ag.pivot_table(index="period", columns="status", values="runs", aggfunc="sum", fill_value=0).reset_index()
        part = partial_flags(pv["period"], f.grain, f.start, f.end)
        series = [(x, label(x), tk.ACCENT if x != "success" else tk.GREY) for x in pv.columns if x != "period"]
        a.add(v.figure(ch.stacked(pv, "period", series, partial=part), "Agent runs per period by status."))
    b = v.Card("Human intervention trends", help="AI recommendations sent to human review per period, by status; "
               "overrides are decisions that changed the recommended action.")
    if hl.empty:
        b.add(v.empty("No AI recommendations reviewed in the period", "check"))
    else:
        pv = hl.pivot_table(index="period", columns="status", values="reviews", aggfunc="sum", fill_value=0).reset_index()
        part = partial_flags(pv["period"], f.grain, f.start, f.end)
        series = [(x, label(x), tk.ACCENT_PALE if x == "pending" else tk.ACCENT) for x in pv.columns if x != "period"]
        b.add(v.figure(ch.stacked(pv, "period", series, partial=part), "AI recommendations reviewed per period."))
    p.row(a, b)

    # ---- automation effectiveness and AI vs manual -------------------------------------------------------------------------
    ab = ctx.data("AUTOMATION_BY_PROCESS")
    a = v.Card("Automation effectiveness", help="Mean minutes per event, manual against fully automated, by process.")
    d = ab.dropna(subset=["manual_min", "auto_min"])
    if d.empty:
        a.add(v.empty())
    else:
        d = d.sort_values("manual_min")
        fig = go.Figure()
        for c_, name, color in (("manual_min", "Manual", tk.GREY), ("auto_min", "Automated", tk.ACCENT)):
            fig.add_scatter(y=[label(x) for x in d["process"]], x=d[c_], name=name, mode="markers",
                            marker=dict(size=11, color=color), hovertemplate=f"%{{y}} · {name}: %{{x:.1f}} min<extra></extra>")
        for pr, lo, hi in zip(d["process"], d["auto_min"], d["manual_min"], strict=True):
            fig.add_shape(type="line", x0=lo, x1=hi, y0=label(pr), y1=label(pr), line=dict(color=tk.GRID, width=3),
                          layer="below")
        ch.log_axis(fig, "x", "min")
        a.add(v.figure(ch.style(fig, max(240, 34 * len(d) + 60)),
                       "Manual against automated processing minutes by process."))
    b = v.Card("AI vs manual detection", help="Violations reviewed in the period by detection source: share confirmed "
               "(precision) and mean investigation hours.")
    ds = ctx.data("DETECTION_SOURCE")
    if ds.empty:
        b.add(v.empty())
    else:
        ds["precision"] = ds["confirmed"] / (ds["confirmed"] + ds["dismissed"]).where(lambda s: s > 0)
        ds = ds.sort_values("precision")
        b.add(v.figure(ch.bar_h(ds, "detection_source", "precision", sort=False,
                                colors=[tk.ACCENT if s == "ml_model" else tk.GREY for s in ds["detection_source"]],
                                text=[f"{pct(x)} · {h:.0f} h · {compact(n)}" if pd.notna(h) else f"{pct(x)} · {compact(n)}"
                                      for x, h, n in zip(ds["precision"], ds["avg_hours"], ds["violations"], strict=True)],
                                hover="%{y}: %{x:.1%} confirmed"),
                       "Confirmed share by detection source; ML model highlighted."))
    p.row(a, b)

    # ---- model evaluation ---------------------------------------------------------------------------------------------------
    c = v.Card("Model evaluation", help="Held-out test split of the active models (fictional labels).")
    rows = []
    for m in (rf, iso):
        t = m.get("metrics", {}).get("test", {})
        if t:
            rows.append({"model": label(m["model_name"]), "version": m.get("model_version"), "precision": t["precision"],
                         "recall": t["recall"], "f1": t["f1"], "roc_auc": t.get("roc_auc"),
                         "false_positive_rate": t.get("false_positive_rate"), "threshold": t.get("threshold")})
    if not rows:
        c.add(v.empty("No active model"))
    else:
        left = [v.table(pd.DataFrame(rows), "Active model metrics on the test split.", config={
            "model": "Model", "version": "Version",
            **{x: col.number(label(x) if x != "roc_auc" else "ROC AUC", format="%.3f")
               for x in ("precision", "recall", "f1", "roc_auc", "false_positive_rate", "threshold")}})]
        right = ([v.figure(ch.confusion(rf_test["confusion_matrix"], height=220), "Random forest test confusion matrix.")]
                 if rf_test.get("confusion_matrix") else [])
        c.add(v.cols(left, right, widths=[3, 2]))
    p.add(c)

    # ---- automation opportunity -----------------------------------------------------------------------------------------------
    c = v.Card("Automation opportunity", help="Processes by manual events (x) and mean manual minutes (y); bubble size "
               "is total manual hours. Top right: largest remaining manual effort.")
    d = ab.dropna(subset=["manual_min"]).copy()
    d = d[d["manual"] > 0]
    if d.empty:
        c.add(v.empty("No manual work", "check"))
    else:
        d["manual_hours"] = d["manual"] * d["manual_min"] / 60
        top = d["manual_hours"].idxmax()
        fig = ch.scatter(d, "manual", "manual_min", size="manual_hours", text="process",
                         color=[tk.ACCENT if i == top else tk.GREY for i in d.index],
                         hover="%{text}<br>%{x:,} manual events · %{y:.1f} min each<extra></extra>", height=340)
        ch.log_axis(fig, "y", "min")
        fig.update_xaxes(title_text="manual events")
        c.add(v.figure(fig, f"Manual effort by process; largest is {label(d.loc[top, 'process'])} at "
                            f"{compact(d.loc[top, 'manual_hours'])} hours."))
    p.add(c)
    return p.to_dict()


DRILLS: dict = {}

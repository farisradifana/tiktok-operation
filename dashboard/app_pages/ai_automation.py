"""AI automation performance: is automation reducing manual work without losing accuracy or human control?"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard.components import charts as ch
from dashboard.components import ui
from dashboard.metrics.logic import compact, label, partial_flags, pct, ratio
from dashboard.styles import tokens as tk

f = ui.filters()
ui.header("AI automation", "Is automation reducing manual work without losing accuracy or human control?", f)

k = ui.row("AI_KPIS", f)
models = ui.data_by("ACTIVE_MODELS")
rf = next((m for m in models.to_dict("records") if m["model_name"].startswith("random_forest")), {})
iso = next((m for m in models.to_dict("records") if m["model_name"].startswith("isolation")), {})
rf_test = rf.get("metrics", {}).get("test", {})

auto, auto_prev = ratio(k["ops_automated"], k["ops_events"]), ratio(k["ops_automated_prev"], k["ops_events_prev"])
man, man_yoy = ratio(k["ops_manual"], k["ops_events"]), ratio(k["ops_manual_yoy"], k["ops_events_yoy"])
reduction = None if man is None or man_yoy is None else man_yoy - man

with st.grid(4, gap="small"):
    ui.kpi("automation_rate", auto, auto_prev, f=f)
    ui.kpi("manual_reduction", reduction, value=None if reduction is None else f"{reduction * 100:+.1f} pp")
    ui.kpi("ai_precision", ratio(k["ml_confirmed"], k["ml_confirmed"] + k["ml_dismissed"]),
           ratio(k["ml_confirmed_prev"], k["ml_confirmed_prev"] + k["ml_dismissed_prev"]), f=f)
    ui.kpi("false_positive_rate", rf_test.get("false_positive_rate"))
    ui.kpi("override_rate", ratio(k["overrides"], k["decided"]))
    ui.kpi("ai_response_ms", k["avg_latency_ms"])
    ui.kpi("agent_success", ratio(k["runs_ok"], k["runs"]))

# ---- agent and human-in-the-loop activity -------------------------------------------------------------------------------
ag = ui.data("AGENT_TREND", f)
hl = ui.data("HITL_TREND", f)
a, b = st.columns(2)
with a, ui.card("Agent execution trends", help="n8n agent runs logged through the Governance API per period, by status."):
    if ag.empty:
        ui.empty("No agent runs logged in the period", ":material/hub:")
    else:
        pv = ag.pivot_table(index="period", columns="status", values="runs", aggfunc="sum", fill_value=0).reset_index()
        part = partial_flags(pv["period"], f.grain, f.start, f.end)
        series = [(c, label(c), tk.ACCENT if c != "success" else tk.GREY) for c in pv.columns if c != "period"]
        ui.chart(ch.stacked(pv, "period", series, partial=part), "Agent runs per period by status.", "ai_runs")
with b, ui.card("Human intervention trends", help="AI recommendations sent to human review per period, by status; "
                "overrides are decisions that changed the recommended action."):
    if hl.empty:
        ui.empty("No AI recommendations reviewed in the period", ":material/person_check:")
    else:
        pv = hl.pivot_table(index="period", columns="status", values="reviews", aggfunc="sum", fill_value=0).reset_index()
        part = partial_flags(pv["period"], f.grain, f.start, f.end)
        series = [(c, label(c), tk.ACCENT_PALE if c == "pending" else tk.ACCENT) for c in pv.columns if c != "period"]
        ui.chart(ch.stacked(pv, "period", series, partial=part), "AI recommendations reviewed per period.", "ai_hitl")

# ---- automation effectiveness and AI vs manual ----------------------------------------------------------------------------
ab = ui.data("AUTOMATION_BY_PROCESS", f)
a, b = st.columns(2)
with a, ui.card("Automation effectiveness", help="Mean minutes per event, manual against fully automated, by process."):
    d = ab.dropna(subset=["manual_min", "auto_min"])
    if d.empty:
        ui.empty()
    else:
        d = d.sort_values("manual_min")
        fig = go.Figure()
        for col, name, color in (("manual_min", "Manual", tk.GREY), ("auto_min", "Automated", tk.ACCENT)):
            fig.add_scatter(y=[label(p) for p in d["process"]], x=d[col], name=name, mode="markers",
                            marker=dict(size=11, color=color), hovertemplate=f"%{{y}} · {name}: %{{x:.1f}} min<extra></extra>")
        for p, lo, hi in zip(d["process"], d["auto_min"], d["manual_min"], strict=True):
            fig.add_shape(type="line", x0=lo, x1=hi, y0=label(p), y1=label(p), line=dict(color=tk.GRID, width=3),
                          layer="below")
        ch.log_axis(fig, "x", "min")
        ui.chart(ch.style(fig, max(240, 34 * len(d) + 60)), "Manual against automated processing minutes by process.", "ai_eff")
with b, ui.card("AI vs manual detection", help="Violations reviewed in the period by detection source: share "
                "confirmed (precision) and mean investigation hours."):
    ds = ui.data("DETECTION_SOURCE", f)
    if ds.empty:
        ui.empty()
    else:
        ds["precision"] = ds["confirmed"] / (ds["confirmed"] + ds["dismissed"]).where(lambda s: s > 0)
        ds = ds.sort_values("precision")
        ui.chart(ch.bar_h(ds, "detection_source", "precision", sort=False,
                          colors=[tk.ACCENT if s == "ml_model" else tk.GREY for s in ds["detection_source"]],
                          text=[f"{pct(p)} · {h:.0f} h · {compact(n)}" if pd.notna(h) else f"{pct(p)} · {compact(n)}"
                                for p, h, n in zip(ds["precision"], ds["avg_hours"], ds["violations"], strict=True)],
                          hover="%{y}: %{x:.1%} confirmed"),
                 "Confirmed share by detection source; ML model highlighted.", "ai_src")

# ---- model evaluation ---------------------------------------------------------------------------------------------------------
with ui.card("Model evaluation", help="Held-out test split of the active models (fictional labels)."):
    rows = []
    for m in (rf, iso):
        t = m.get("metrics", {}).get("test", {})
        if t:
            rows.append({"model": label(m["model_name"]), "version": m.get("model_version"), "precision": t["precision"],
                         "recall": t["recall"], "f1": t["f1"], "roc_auc": t.get("roc_auc"),
                         "false_positive_rate": t.get("false_positive_rate"), "threshold": t.get("threshold")})
    if not rows:
        ui.empty("No active model")
    else:
        a, b = st.columns([3, 2])
        with a:
            ui.table(pd.DataFrame(rows), "Active model metrics on the test split.", "ai_models", config={
                "model": "Model", "version": "Version",
                **{c: st.column_config.NumberColumn(label(c) if c != "roc_auc" else "ROC AUC", format="%.3f")
                   for c in ("precision", "recall", "f1", "roc_auc", "false_positive_rate", "threshold")}})
        with b:
            if rf_test.get("confusion_matrix"):
                ui.chart(ch.confusion(rf_test["confusion_matrix"], height=220), "Random forest test confusion matrix.",
                         "ai_cm")

# ---- automation opportunity ---------------------------------------------------------------------------------------------------
with ui.card("Automation opportunity", help="Processes by manual events (x) and mean manual minutes (y); bubble size "
             "is total manual hours. Top right: largest remaining manual effort."):
    d = ab.dropna(subset=["manual_min"]).copy()
    d = d[d["manual"] > 0]
    if d.empty:
        ui.empty("No manual work", ":material/check_circle:")
    else:
        d["manual_hours"] = d["manual"] * d["manual_min"] / 60
        top = d["manual_hours"].idxmax()
        fig = ch.scatter(d, "manual", "manual_min", size="manual_hours", text="process",
                         color=[tk.ACCENT if i == top else tk.GREY for i in d.index],
                         hover="%{text}<br>%{x:,} manual events · %{y:.1f} min each<extra></extra>", height=340)
        ch.log_axis(fig, "y", "min")
        fig.update_xaxes(title_text="manual events")
        ui.chart(fig, f"Manual effort by process; largest is {label(d.loc[top, 'process'])} at "
                      f"{compact(d.loc[top, 'manual_hours'])} hours.", "ai_opp")

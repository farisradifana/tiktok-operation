"""Investigation performance: are cases closed on time, and where do they stall?"""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard.components import charts as ch
from dashboard.components import ui
from dashboard.metrics.catalog import THRESHOLDS
from dashboard.metrics.logic import (
    AGE_BUCKETS,
    age_bucket,
    compact,
    label,
    partial_flags,
    pct,
    ratio,
)
from dashboard.styles import tokens as tk

f = ui.filters()
ui.header("Investigations", "Are investigations closed on time, and where do they stall?", f)

k = ui.row("INVESTIGATION_KPIS", f)
ap = ui.row("APPEAL_STATS", f)
sla = ratio(k["met"], (k["met"] or 0) + (k["breached"] or 0))
sla_prev = ratio(k["met_prev"], (k["met_prev"] or 0) + (k["breached_prev"] or 0))

with st.grid(3, gap="small"):
    ui.kpi("total_investigations", k["started"], k["started_prev"], f=f)
    ui.kpi("avg_investigation_hours", k["avg_hours"], k["avg_hours_prev"], f=f)
    ui.kpi("investigation_backlog", k["backlog"])
    ui.kpi("investigation_sla", sla, sla_prev, f=f)
    ui.kpi("completion_rate", ratio(k["closed"], k["started"]), ratio(k["closed_prev"], k["started_prev"]), f=f)
    ui.kpi("reversal_rate", ratio(ap.get("reversed"), ap.get("resolved")),
           ratio(ap.get("reversed_prev"), ap.get("resolved_prev")), f=f)

# ---- processing trend -----------------------------------------------------------------------------------------------
tr = ui.data("INVESTIGATION_TREND", f)
a, b = st.columns(2)
with a, ui.card("Processing trend", help="Investigations started and closed per period (by start date)."):
    if tr.empty:
        ui.empty()
    else:
        part = partial_flags(tr["period"], f.grain, f.start, f.end)
        ui.chart(ch.lines(tr, "period", [("started", "Started", tk.GREY), ("closed", "Closed", tk.ACCENT)], partial=part,
                          fmt=",.0f"), "Investigations started and closed per period.", "iv_trend")
with b, ui.card("SLA achievement", help="Share of investigations meeting the severity SLA per period. Dashed line: "
                f"alert threshold {pct(THRESHOLDS['investigation_sla_min'], 0)}."):
    if tr.empty:
        ui.empty()
    else:
        tr["sla"] = tr["met"] / (tr["met"] + tr["breached"]).where(lambda s: s > 0)
        part = partial_flags(tr["period"], f.grain, f.start, f.end)
        ui.chart(ch.lines(tr, "period", [("sla", "SLA met", tk.ACCENT)], partial=part,
                          target=THRESHOLDS["investigation_sla_min"], target_label="threshold"),
                 "Investigation SLA achievement per period against the threshold.", "iv_sla")

# ---- status, outcomes, aging ----------------------------------------------------------------------------------------
cases = ui.data("OPEN_CASES", f)
a, b, c = st.columns(3)
with a, ui.card("Investigation status", help="Investigations started in the period by current status."):
    s = ui.data("INVESTIGATION_STATUS", f)
    if s.empty:
        ui.empty()
    else:
        ui.chart(ch.bar_h(s, "investigation_status", "investigations",
                          colors=[tk.ACCENT if x == "escalated" else (tk.GREY if x == "closed" else tk.GREY)
                                  for x in s["investigation_status"]],
                          text=[compact(v) for v in s["investigations"]], height=220),
                 "Investigations by status.", "iv_status")
with b, ui.card("Investigation outcomes", help="Result of investigations started in the period."):
    o = ui.data("INVESTIGATION_OUTCOMES", f)
    if o.empty:
        ui.empty()
    else:
        ui.chart(ch.bar_h(o, "result", "investigations",
                          colors=[tk.ACCENT if r == "violation_confirmed" else tk.GREY for r in o["result"]],
                          text=[f"{compact(v)} · {pct(v / o['investigations'].sum(), 0)}" for v in o["investigations"]],
                          height=220),
                 "Investigation outcomes.", "iv_out")
with c, ui.card("Case aging", help="Open investigations by days since start, at the period end. Orange: older than "
                "7 days."):
    if cases.empty:
        ui.empty("No open cases", ":material/check_circle:")
    else:
        cases["bucket"] = cases["age_days"].map(age_bucket)
        ag = cases.groupby("bucket").size().reindex([b_[2] for b_ in AGE_BUCKETS], fill_value=0).reset_index()
        ag.columns = ["bucket", "cases"]
        ui.chart(ch.bar_h(ag, "bucket", "cases", sort=False, labels=False,
                          colors=[tk.ACCENT if b_ in ("0-1 d", "2-3 d", "4-7 d") else tk.WARN for b_ in ag["bucket"]],
                          text=[compact(v) for v in ag["cases"]], height=220, hover="%{y}: %{x:,} open cases"),
                 "Open investigations by age.", "iv_age")

# ---- bottlenecks ------------------------------------------------------------------------------------------------------
with ui.card("Bottleneck analysis", help="Hours to close by severity: mean, 90th percentile and the SLA target. "
             "Orange: p90 above target."):
    bt = ui.data("SEVERITY_BOTTLENECK", f)
    if bt.empty:
        ui.empty()
    else:
        a, b = st.columns([3, 2])
        with a:
            fig = go.Figure()
            sev = [label(x) for x in bt["severity"]]
            fig.add_bar(y=sev, x=bt["avg_hours"], name="Mean", orientation="h", marker_color=tk.GREY,
                        hovertemplate="%{y} · mean %{x:.1f} h<extra></extra>")
            fig.add_bar(y=sev, x=bt["p90_hours"], name="p90", orientation="h",
                        marker_color=[tk.ACCENT if pd.notna(p) and pd.notna(t) and p > t else tk.GREY_PALE for p, t in zip(bt["p90_hours"],
                                                                                         bt["target_hours"], strict=True)],
                        hovertemplate="%{y} · p90 %{x:.1f} h<extra></extra>")
            fig.add_scatter(y=sev, x=bt["target_hours"], name="SLA target", mode="markers",
                            marker=dict(symbol="line-ns", size=22, line=dict(width=2.5, color=tk.VIOLET)),
                            hovertemplate="%{y} · target %{x} h<extra></extra>")
            fig.update_layout(barmode="group")
            ui.chart(ch.style(fig, 260), "Mean and p90 hours to close by severity against SLA targets.", "iv_bottle")
        with b:
            bt["breach_rate"] = bt["breached"] / (bt["met"] + bt["breached"]).where(lambda s: s > 0)
            ui.table(bt[["severity", "target_hours", "cases", "breach_rate"]], "SLA breach rate by severity.",
                     "iv_bottle_t", config={"severity": "Severity", "target_hours": "Target h", "cases": "Cases",
                                            "breach_rate": st.column_config.ProgressColumn("Breach rate", min_value=0.0,
                                                                                            max_value=1.0, format="percent")})

# ---- investigators with drill-down ----------------------------------------------------------------------------------
inv = ui.data("INVESTIGATORS", f)
with ui.card("Investigator performance", help="Cases started in the period per investigator. Select a row for the "
             "investigator's cases."):
    if inv.empty:
        ui.empty()
        ev = None
    else:
        inv["sla"] = inv["met"] / (inv["met"] + inv["breached"]).where(lambda s: s > 0)
        inv["confirm_rate"] = inv["confirmed"] / inv["closed"].where(lambda s: s > 0)
        ev = ui.table(inv, "Investigator workload, speed and SLA.", "iv_people", select=True, height=320,
                      order=["investigator_id", "team", "cases", "open", "avg_hours", "sla", "confirm_rate"], config={
                          "investigator_id": "Investigator", "team": "Team", "cases": "Cases", "open": "Open",
                          "avg_hours": st.column_config.NumberColumn("Avg hours", format="%.1f"),
                          "sla": st.column_config.ProgressColumn("SLA met", min_value=0.0, max_value=1.0, format="percent"),
                          "confirm_rate": st.column_config.NumberColumn("Confirmed", format="percent")})
    who = ui.selected_row(ev, inv) if ev is not None else None
    if who:
        det = ui.data("DRILL_INVESTIGATOR_CASES", f, investigator=who["investigator_id"])
        st.markdown(f"**{who['investigator_id']}** · {who['team']} · cases in the period")
        ui.table(det, f"Cases of {who['investigator_id']}.", "iv_cases", height=260)

with ui.card("Oldest open cases", help="Open investigations at the period end, oldest first."):
    if cases.empty:
        ui.empty("No open cases", ":material/check_circle:")
    else:
        show = cases.drop(columns=["bucket"], errors="ignore").head(100)
        show["started"] = pd.to_datetime(show["started"])
        ui.table(show, "Oldest open investigations.", "iv_open", height=280, config={
            "investigation_id": "Investigation", "violation_id": "Violation", "seller_id": "Seller",
            "investigation_status": "Status", "violation_type": "Type", "violation_severity": "Severity",
            "team": "Team", "investigator_id": "Investigator",
            "started": st.column_config.DateColumn("Started", format="D MMM YYYY"), "age_days": "Age (d)"})

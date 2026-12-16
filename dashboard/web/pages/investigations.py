"""Investigation performance: are cases closed on time, and where do they stall?"""
from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

from dashboard.components import charts as ch
from dashboard.components import tables as col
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
from dashboard.web import view as v


def build(ctx: v.Ctx) -> dict:
    f = ctx.f
    p = v.Page("Investigations", "Are investigations closed on time, and where do they stall?", f)
    k = ctx.row("INVESTIGATION_KPIS")
    ap = ctx.row("APPEAL_STATS")
    sla = ratio(k["met"], (k["met"] or 0) + (k["breached"] or 0))
    sla_prev = ratio(k["met_prev"], (k["met_prev"] or 0) + (k["breached_prev"] or 0))
    p.kpis([
        v.kpi("total_investigations", k["started"], k["started_prev"], f=f),
        v.kpi("avg_investigation_hours", k["avg_hours"], k["avg_hours_prev"], f=f),
        v.kpi("investigation_backlog", k["backlog"]),
        v.kpi("investigation_sla", sla, sla_prev, f=f),
        v.kpi("completion_rate", ratio(k["closed"], k["started"]), ratio(k["closed_prev"], k["started_prev"]), f=f),
        v.kpi("reversal_rate", ratio(ap.get("reversed"), ap.get("resolved")),
              ratio(ap.get("reversed_prev"), ap.get("resolved_prev")), f=f),
    ], cols=3)

    # ---- processing trend ------------------------------------------------------------------------------------------
    tr = ctx.data("INVESTIGATION_TREND")
    a = v.Card("Processing trend", help="Investigations started and closed per period (by start date).")
    b = v.Card("SLA achievement", help="Share of investigations meeting the severity SLA per period. Dashed line: "
               f"alert threshold {pct(THRESHOLDS['investigation_sla_min'], 0)}.")
    if tr.empty:
        a.add(v.empty())
        b.add(v.empty())
    else:
        part = partial_flags(tr["period"], f.grain, f.start, f.end)
        a.add(v.figure(ch.lines(tr, "period", [("started", "Started", tk.GREY), ("closed", "Closed", tk.ACCENT)],
                                partial=part, fmt=",.0f"), "Investigations started and closed per period."))
        tr["sla"] = tr["met"] / (tr["met"] + tr["breached"]).where(lambda s: s > 0)
        b.add(v.figure(ch.lines(tr, "period", [("sla", "SLA met", tk.ACCENT)], partial=part,
                                target=THRESHOLDS["investigation_sla_min"], target_label="threshold"),
                       "Investigation SLA achievement per period against the threshold."))
    p.row(a, b)

    # ---- status, outcomes, aging -------------------------------------------------------------------------------------
    cases = ctx.data("OPEN_CASES")
    a = v.Card("Investigation status", help="Investigations started in the period by current status.")
    s = ctx.data("INVESTIGATION_STATUS")
    if s.empty:
        a.add(v.empty())
    else:
        a.add(v.figure(ch.bar_h(s, "investigation_status", "investigations",
                                colors=[tk.ACCENT if x == "escalated" else tk.GREY for x in s["investigation_status"]],
                                text=[compact(x) for x in s["investigations"]], height=220), "Investigations by status."))
    b = v.Card("Investigation outcomes", help="Result of investigations started in the period.")
    o = ctx.data("INVESTIGATION_OUTCOMES")
    if o.empty:
        b.add(v.empty())
    else:
        b.add(v.figure(ch.bar_h(o, "result", "investigations",
                                colors=[tk.ACCENT if r == "violation_confirmed" else tk.GREY for r in o["result"]],
                                text=[f"{compact(x)} · {pct(x / o['investigations'].sum(), 0)}" for x in o["investigations"]],
                                height=220), "Investigation outcomes."))
    c = v.Card("Case aging", help="Open investigations by days since start, at the period end. Orange: older than "
               "7 days.")
    if cases.empty:
        c.add(v.empty("No open cases", "check"))
    else:
        cases["bucket"] = cases["age_days"].map(age_bucket)
        ag = cases.groupby("bucket").size().reindex([x[2] for x in AGE_BUCKETS], fill_value=0).reset_index()
        ag.columns = ["bucket", "cases"]
        c.add(v.figure(ch.bar_h(ag, "bucket", "cases", sort=False, labels=False,
                                colors=[tk.ACCENT if x in ("0-1 d", "2-3 d", "4-7 d") else tk.WARN for x in ag["bucket"]],
                                text=[compact(x) for x in ag["cases"]], height=220, hover="%{y}: %{x:,} open cases"),
                       "Open investigations by age."))
    p.row(a, b, c)

    # ---- bottlenecks -------------------------------------------------------------------------------------------------
    c = v.Card("Bottleneck analysis", help="Hours to close by severity: mean, 90th percentile and the SLA target. "
               "Orange: p90 above target.")
    bt = ctx.data("SEVERITY_BOTTLENECK")
    if bt.empty:
        c.add(v.empty())
    else:
        fig = go.Figure()
        sev = [label(x) for x in bt["severity"]]
        fig.add_bar(y=sev, x=bt["avg_hours"], name="Mean", orientation="h", marker_color=tk.GREY,
                    hovertemplate="%{y} · mean %{x:.1f} h<extra></extra>")
        fig.add_bar(y=sev, x=bt["p90_hours"], name="p90", orientation="h",
                    marker_color=[tk.ACCENT if pd.notna(x) and pd.notna(t) and x > t else tk.GREY_PALE
                                  for x, t in zip(bt["p90_hours"], bt["target_hours"], strict=True)],
                    hovertemplate="%{y} · p90 %{x:.1f} h<extra></extra>")
        fig.add_scatter(y=sev, x=bt["target_hours"], name="SLA target", mode="markers",
                        marker=dict(symbol="line-ns", size=22, line=dict(width=2.5, color=tk.VIOLET)),
                        hovertemplate="%{y} · target %{x} h<extra></extra>")
        fig.update_layout(barmode="group")
        bt["breach_rate"] = bt["breached"] / (bt["met"] + bt["breached"]).where(lambda s: s > 0)
        c.add(v.cols([v.figure(ch.style(fig, 260), "Mean and p90 hours to close by severity against SLA targets.")],
                     [v.table(bt[["severity", "target_hours", "cases", "breach_rate"]], "SLA breach rate by severity.",
                              config={"severity": "Severity", "target_hours": "Target h", "cases": "Cases",
                                      "breach_rate": col.progress("Breach rate", min_value=0.0, max_value=1.0,
                                                                  format="percent")})],
                     widths=[3, 2]))
    p.add(c)

    # ---- investigators with drill-down -------------------------------------------------------------------------------
    inv = ctx.data("INVESTIGATORS")
    c = v.Card("Investigator performance", help="Cases started in the period per investigator. Select a row for the "
               "investigator's cases.")
    if inv.empty:
        c.add(v.empty())
    else:
        inv["sla"] = inv["met"] / (inv["met"] + inv["breached"]).where(lambda s: s > 0)
        inv["confirm_rate"] = inv["confirmed"] / inv["closed"].where(lambda s: s > 0)
        c.add(v.table(inv, "Investigator workload, speed and SLA.", height=320,
                      select={"drill": "investigator", "slot": "iv_cases"}, keys=["investigator_id"],
                      order=["investigator_id", "team", "cases", "open", "avg_hours", "sla", "confirm_rate"], config={
                          "investigator_id": "Investigator", "team": "Team", "cases": "Cases", "open": "Open",
                          "avg_hours": col.number("Avg hours", format="%.1f"),
                          "sla": col.progress("SLA met", min_value=0.0, max_value=1.0, format="percent"),
                          "confirm_rate": col.number("Confirmed", format="percent")}),
              v.slot("iv_cases"))
    p.add(c)

    c = v.Card("Oldest open cases", help="Open investigations at the period end, oldest first.")
    if cases.empty:
        c.add(v.empty("No open cases", "check"))
    else:
        show = cases.drop(columns=["bucket"], errors="ignore").head(100)
        show["started"] = pd.to_datetime(show["started"])
        c.add(v.table(show, "Oldest open investigations.", height=280, config={
            "investigation_id": "Investigation", "violation_id": "Violation", "seller_id": "Seller",
            "investigation_status": "Status", "violation_type": "Type", "violation_severity": "Severity",
            "team": "Team", "investigator_id": "Investigator", "started": col.date("Started"), "age_days": "Age (d)"}))
    p.add(c)
    return p.to_dict()


def drill_investigator(ctx: v.Ctx, value: str) -> list[dict]:
    inv = ctx.data("INVESTIGATORS")
    hit = inv[inv["investigator_id"] == value]
    if hit.empty:
        return [v.empty("Unknown investigator")]
    det = ctx.data("DRILL_INVESTIGATOR_CASES", investigator=value)
    return [v.note(f"{hit.iloc[0]['team']} · cases in the period", strong=value),
            v.table(det, f"Cases of {value}.", height=260)]


DRILLS = {"investigator": drill_investigator}

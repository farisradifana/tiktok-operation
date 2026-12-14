"""Operational efficiency: where does governance work slow down, fail or pile up?"""
import pandas as pd
import streamlit as st

from dashboard.components import charts as ch
from dashboard.components import ui
from dashboard.metrics.catalog import THRESHOLDS
from dashboard.metrics.logic import compact, label, partial_flags, pct, ratio
from dashboard.styles import tokens as tk

f = ui.filters()
ui.header("Operational efficiency", "Where does governance work slow down, fail or pile up?", f)

k = ui.row("OPS_KPIS", f)
backlog = ui.data("OPS_BACKLOG", f)

with st.grid(3, gap="small"):
    ui.kpi("avg_processing_minutes", k["avg_min"], k["avg_min_prev"], f=f)
    ui.kpi("ops_sla", ratio(k["met"], k["events"]), ratio(k["met_prev"], k["events_prev"]), f=f)
    ui.kpi("ops_error_rate", ratio(k["errors"], k["events"]), ratio(k["errors_prev"], k["events_prev"]), f=f)
    ui.kpi("manual_workload", k["manual"], k["manual_prev"], f=f)
    ui.kpi("clean_completion", ratio(k["clean"], k["events"]), ratio(k["clean_prev"], k["events_prev"]), f=f)
    ui.kpi("ops_backlog", int(backlog["items"].sum()) if not backlog.empty else None)

# ---- process bottlenecks ------------------------------------------------------------------------------------------
proc = ui.data("OPS_BY_PROCESS", f)
a, b = st.columns(2)
with a, ui.card("Processing time distribution", help="Minutes per event by process: box = p25 to p75, line = "
                "median, whiskers = p10 and p90. Log scale. Orange: the three slowest medians."):
    if proc.empty:
        ui.empty()
    else:
        slow = set(proc.assign(m=proc["q"].map(lambda q: q[2])).nlargest(3, "m")["process"])
        ui.chart(ch.box_quantiles(proc, "process", "q", highlight=slow), "Processing time spread by process.",
                 "op_box")
with b, ui.card("Process bottlenecks", help="SLA breach rate by process. Orange: above the process average."):
    if proc.empty:
        ui.empty()
    else:
        avg = float((proc["breach_rate"] * proc["events"]).sum() / proc["events"].sum())
        ui.chart(ch.bar_h(proc, "process", "breach_rate",
                          colors=[tk.ACCENT if r > avg else tk.GREY for r in proc["breach_rate"]],
                          text=[f"{pct(r)} · {compact(n)} events" for r, n in zip(proc["breach_rate"], proc["events"], strict=True)],
                          hover="%{y}: %{x:.1%} breached"),
                 "SLA breach rate by process.", "op_breach")

# ---- teams and workflow ---------------------------------------------------------------------------------------------
a, b = st.columns([3, 2])
with a, ui.card("Team performance", help="Events in the period per assigned team."):
    tm = ui.data("OPS_BY_TEAM", f)
    if tm.empty:
        ui.empty()
    else:
        ui.table(tm, "Throughput, speed, SLA and errors by team.", "op_team", config={
            "team": "Team", "events": "Events",
            "avg_min": st.column_config.NumberColumn("Avg min", format="%.1f"),
            "p90_min": st.column_config.NumberColumn("p90 min", format="%.1f"),
            "breach_rate": st.column_config.ProgressColumn("Breached", min_value=0.0, max_value=1.0, format="percent"),
            "error_rate": st.column_config.ProgressColumn("Errors", min_value=0.0, max_value=1.0, format="percent"),
            "manual_share": st.column_config.ProgressColumn("Manual", min_value=0.0, max_value=1.0, format="percent")})
with b, ui.card("Operational backlog", help=ui.metric("ops_backlog").definition + " Not split by team."):
    if backlog.empty or backlog["items"].sum() == 0:
        ui.empty("No open items", ":material/check_circle:")
    else:
        ui.chart(ch.bar_h(backlog, "queue", "items", colors=tk.ACCENT, text=[compact(v) for v in backlog["items"]],
                          labels=False, height=230), "Open items by governance queue.", "op_backlog")

wf = ui.data("OPS_BY_AUTOMATION", f)
with ui.card("Workflow performance", help="Events by automation status: mean minutes, SLA breach and error rates."):
    if wf.empty:
        ui.empty()
    else:
        order = {"manual": 0, "semi_automated": 1, "automated": 2}
        wf = wf.sort_values("automation_status", key=lambda s: s.map(order))
        with st.grid(3, gap="small"):
            for r in wf.itertuples():
                st.metric(label(r.automation_status), f"{r.avg_min:.1f} min", border=True,
                          help=f"{compact(r.events)} events · {pct(r.breach_rate)} breached · {pct(r.error_rate)} errors")

# ---- errors -------------------------------------------------------------------------------------------------------------
et = ui.data("OPS_ERROR_TREND", f)
a, b = st.columns(2)
with a, ui.card("Error trends", help=f"Error rate per period by error type. Threshold {pct(THRESHOLDS['ops_error_rate_max'], 0)}."):
    if et.empty:
        ui.empty()
    else:
        tot = et.groupby("period")["events"].sum()
        err = et[et["error_type"] != "none"].pivot_table(index="period", columns="error_type", values="events",
                                                          aggfunc="sum", fill_value=0)
        rates = err.div(tot, axis=0).reset_index()
        part = partial_flags(rates["period"], f.grain, f.start, f.end)
        palette = [tk.WARN, tk.ACCENT, tk.ACCENT_SOFT, tk.GREY, tk.DOWN, tk.MONEY]
        cols = sorted(err.columns, key=lambda c: -err[c].sum())
        ui.chart(ch.stacked(rates, "period", [(c, label(c), palette[i % len(palette)]) for i, c in enumerate(cols)],
                            partial=part, pct=True), "Operational error rate per period by error type.", "op_err")
with b, ui.card("Root cause distribution", help="Events with an error in the period by type, largest first. Click a bar "
                "for the events."):
    rc = et[et["error_type"] != "none"].groupby("error_type", as_index=False)["events"].sum()
    if rc.empty:
        ui.empty("No errors", ":material/check_circle:")
        ev = None
    else:
        rc = rc.sort_values("events", ascending=False)
        rc["cum"] = rc["events"].cumsum() / rc["events"].sum()
        ev = ui.chart(ch.bar_h(rc, "error_type", "events", colors=[tk.ACCENT] + [tk.GREY] * (len(rc) - 1),
                               text=[f"{compact(v)} · cum {pct(c, 0)}" for v, c in zip(rc["events"], rc["cum"], strict=True)]),
                      f"Errors by root cause; largest is {label(rc.iloc[0]['error_type'])}.", "op_rc", select=True)
    y = ui.picked(ev) if ev is not None else None
    if y:
        code = y.lower().replace(" ", "_")
        evs = ui.data("DRILL_ERROR_EVENTS", f, error_type=code)
        evs["event_timestamp"] = pd.to_datetime(evs["event_timestamp"])
        st.markdown(f"**{y}** · latest events")
        ui.table(evs, f"Latest {y} events.", "op_rc_events", height=240, config={
            "event_id": "Event", "event_timestamp": st.column_config.DatetimeColumn("When", format="D MMM YYYY HH:mm"),
            "process_name": "Process", "assigned_team": "Team", "automation_status": "Automation",
            "sla_status": "SLA", "minutes": "Minutes"})

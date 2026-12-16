"""Operational efficiency: where does governance work slow down, fail or pile up?"""
from __future__ import annotations

import pandas as pd

from dashboard.components import charts as ch
from dashboard.components import tables as col
from dashboard.metrics.catalog import THRESHOLDS, metric
from dashboard.metrics.logic import compact, label, partial_flags, pct, ratio
from dashboard.styles import tokens as tk
from dashboard.web import view as v


def build(ctx: v.Ctx) -> dict:
    f = ctx.f
    p = v.Page("Operational efficiency", "Where does governance work slow down, fail or pile up?", f)
    k = ctx.row("OPS_KPIS")
    backlog = ctx.data("OPS_BACKLOG")
    p.kpis([
        v.kpi("avg_processing_minutes", k["avg_min"], k["avg_min_prev"], f=f),
        v.kpi("ops_sla", ratio(k["met"], k["events"]), ratio(k["met_prev"], k["events_prev"]), f=f),
        v.kpi("ops_error_rate", ratio(k["errors"], k["events"]), ratio(k["errors_prev"], k["events_prev"]), f=f),
        v.kpi("manual_workload", k["manual"], k["manual_prev"], f=f),
        v.kpi("clean_completion", ratio(k["clean"], k["events"]), ratio(k["clean_prev"], k["events_prev"]), f=f),
        v.kpi("ops_backlog", int(backlog["items"].sum()) if not backlog.empty else None),
    ], cols=3)

    # ---- process bottlenecks ---------------------------------------------------------------------------------------
    proc = ctx.data("OPS_BY_PROCESS")
    a = v.Card("Processing time distribution", help="Minutes per event by process: box = p25 to p75, line = median, "
               "whiskers = p10 and p90. Log scale. Orange: the three slowest medians.")
    b = v.Card("Process bottlenecks", help="SLA breach rate by process. Orange: above the process average.")
    if proc.empty:
        a.add(v.empty())
        b.add(v.empty())
    else:
        slow = set(proc.assign(m=proc["q"].map(lambda q: q[2])).nlargest(3, "m")["process"])
        a.add(v.figure(ch.box_quantiles(proc, "process", "q", highlight=slow), "Processing time spread by process."))
        avg = float((proc["breach_rate"] * proc["events"]).sum() / proc["events"].sum())
        b.add(v.figure(ch.bar_h(proc, "process", "breach_rate",
                                colors=[tk.ACCENT if r > avg else tk.GREY for r in proc["breach_rate"]],
                                text=[f"{pct(r)} · {compact(n)} events" for r, n in zip(proc["breach_rate"], proc["events"], strict=True)],
                                hover="%{y}: %{x:.1%} breached"), "SLA breach rate by process."))
    p.row(a, b)

    # ---- teams and workflow ----------------------------------------------------------------------------------------
    a = v.Card("Team performance", help="Events in the period per assigned team.")
    tm = ctx.data("OPS_BY_TEAM")
    if tm.empty:
        a.add(v.empty())
    else:
        a.add(v.table(tm, "Throughput, speed, SLA and errors by team.", config={
            "team": "Team", "events": "Events", "avg_min": col.number("Avg min", format="%.1f"),
            "p90_min": col.number("p90 min", format="%.1f"),
            "breach_rate": col.progress("Breached", min_value=0.0, max_value=1.0, format="percent"),
            "error_rate": col.progress("Errors", min_value=0.0, max_value=1.0, format="percent"),
            "manual_share": col.progress("Manual", min_value=0.0, max_value=1.0, format="percent")}))
    b = v.Card("Operational backlog", help=metric("ops_backlog").definition + " Not split by team.")
    if backlog.empty or backlog["items"].sum() == 0:
        b.add(v.empty("No open items", "check"))
    else:
        b.add(v.figure(ch.bar_h(backlog, "queue", "items", colors=tk.ACCENT, text=[compact(x) for x in backlog["items"]],
                                labels=False, height=230), "Open items by governance queue."))
    p.row(a, b, widths=[3, 2])

    wf = ctx.data("OPS_BY_AUTOMATION")
    c = v.Card("Workflow performance", help="Events by automation status: mean minutes, SLA breach and error rates.")
    if wf.empty:
        c.add(v.empty())
    else:
        order = {"manual": 0, "semi_automated": 1, "automated": 2}
        wf = wf.sort_values("automation_status", key=lambda s: s.map(order))
        c.add(v.tiles([v.tile(label(r.automation_status), f"{r.avg_min:.1f} min",
                              f"{compact(r.events)} events · {pct(r.breach_rate)} breached · {pct(r.error_rate)} errors")
                       for r in wf.itertuples()], cols=3))
    p.add(c)

    # ---- errors ------------------------------------------------------------------------------------------------------
    et = ctx.data("OPS_ERROR_TREND")
    a = v.Card("Error trends", help=f"Error rate per period by error type. Threshold "
               f"{pct(THRESHOLDS['ops_error_rate_max'], 0)}.")
    if et.empty:
        a.add(v.empty())
    else:
        tot = et.groupby("period")["events"].sum()
        err = et[et["error_type"] != "none"].pivot_table(index="period", columns="error_type", values="events",
                                                          aggfunc="sum", fill_value=0)
        rates = err.div(tot, axis=0).reset_index()
        part = partial_flags(rates["period"], f.grain, f.start, f.end)
        palette = [tk.WARN, tk.ACCENT, tk.ACCENT_SOFT, tk.GREY, tk.DOWN, tk.MONEY]
        cols_ = sorted(err.columns, key=lambda x: -err[x].sum())
        a.add(v.figure(ch.stacked(rates, "period", [(x, label(x), palette[i % len(palette)]) for i, x in enumerate(cols_)],
                                  partial=part, pct=True), "Operational error rate per period by error type."))
    b = v.Card("Root cause distribution", help="Events with an error in the period by type, largest first. Click a bar "
               "for the events.")
    rc = et[et["error_type"] != "none"].groupby("error_type", as_index=False)["events"].sum() if not et.empty else et
    if rc.empty:
        b.add(v.empty("No errors", "check"))
    else:
        rc = rc.sort_values("events", ascending=False)
        rc["cum"] = rc["events"].cumsum() / rc["events"].sum()
        b.add(v.figure(ch.bar_h(rc, "error_type", "events", colors=[tk.ACCENT] + [tk.GREY] * (len(rc) - 1),
                                text=[f"{compact(x)} · cum {pct(c_, 0)}" for x, c_ in zip(rc["events"], rc["cum"], strict=True)]),
                       f"Errors by root cause; largest is {label(rc.iloc[0]['error_type'])}.",
                       click={"drill": "errors", "slot": "op_rc"}),
              v.slot("op_rc"))
    p.row(a, b)
    return p.to_dict()


def drill_errors(ctx: v.Ctx, value: str) -> list[dict]:
    et = ctx.data("OPS_ERROR_TREND")
    code = next((x for x in set(et["error_type"]) if x != "none" and (label(x) == value or x == value)), None)
    if code is None:
        return [v.empty("Unknown error type")]
    evs = ctx.data("DRILL_ERROR_EVENTS", error_type=code)
    evs["event_timestamp"] = pd.to_datetime(evs["event_timestamp"])
    return [v.note("latest events", strong=label(code)),
            v.table(evs, f"Latest {label(code)} events.", height=240, config={
                "event_id": "Event", "event_timestamp": col.datetime("When", format="D MMM YYYY HH:mm"),
                "process_name": "Process", "assigned_team": "Team", "automation_status": "Automation",
                "sla_status": "SLA", "minutes": "Minutes"})]


DRILLS = {"errors": drill_errors}

"""Executive governance overview: what is the current overall health of the governance operation?"""
from __future__ import annotations

from dashboard.components import charts as ch
from dashboard.components import tables as col
from dashboard.metrics.logic import alerts, compact, label, partial_flags, pct, ratio
from dashboard.styles import tokens as tk
from dashboard.web import view as v


def build(ctx: v.Ctx) -> dict:
    f = ctx.f
    p = v.Page("Executive overview", "What is the current overall health of the governance operation?", f)
    k = ctx.row("OVERVIEW_KPIS")
    ap = ctx.row("APPEAL_STATS")
    by_type = ctx.data("VIOLATIONS_BY_TYPE")

    p.kpis([
        v.kpi("total_sellers", k["sellers"]),
        v.kpi("total_products", k["products"]),
        v.kpi("total_transactions", k["txn"], k["txn_prev"], f=f),
        v.kpi("total_violations", k["viol"], k["viol_prev"], f=f),
        v.kpi("high_risk_sellers", k["high_risk"]),
        v.kpi("open_investigations", k["open_inv"]),
        v.kpi("enforcement_rate", ratio(k["enforced"], k["confirmed"]), ratio(k["enforced_prev"], k["confirmed_prev"]),
              f=f),
        v.kpi("appeal_rate", ratio(k["appealed"], k["enf"]), ratio(k["appealed_prev"], k["enf_prev"]), f=f),
    ], cols=4)

    # ---- what needs attention ------------------------------------------------------------------------------------
    found = alerts(k, by_type, ap)
    c = v.Card("Operational alerts", help="Problem rules and thresholds: docs/DASHBOARD.md → Alerts.")
    if not found:
        c.add(v.empty("No rule is breached", "check"))
    else:
        c.add({"kind": "alerts", "items": [{"level": a.level, "value": a.value, "title": a.title, "rule": a.rule,
                                            "page": a.page, "action": a.action} for a in found]})
    p.add(c)

    # ---- main view: trend ----------------------------------------------------------------------------------------
    trend = ctx.data("OVERVIEW_TREND")
    c = v.Card("Governance performance", help="Violations by review outcome per period, enforcement actions as a "
               "line. Lighter bars are periods the filter window cuts.")
    if trend.empty:
        c.add(v.empty())
    else:
        part = partial_flags(trend["period"], f.grain, f.start, f.end)
        fig = ch.stacked(trend, "period", [("confirmed", "Confirmed", tk.ACCENT), ("dismissed", "Dismissed", tk.GREY_PALE),
                                           ("pending", "Pending review", tk.ACCENT_PALE)], partial=part, height=320)
        fig.add_scatter(x=trend["period"], y=trend["enforcements"], name="Enforcements", mode="lines+markers",
                        line=dict(color=tk.SECOND, width=2), marker=dict(size=4),
                        hovertemplate="%{x|%d %b %Y} · Enforcements: %{y:,}<extra></extra>")
        c.add(v.figure(fig, f"Violations per {f.grain} by outcome with enforcement actions; latest period "
                            f"{compact(trend['confirmed'].iloc[-1])} confirmed."))
    p.add(c)

    # ---- breakdowns ----------------------------------------------------------------------------------------------
    a = v.Card("Violation distribution", help="Violations in the period by type. Orange: up more than 20% on a base "
               "of at least 30. Click a bar to filter every page to that type.")
    d = by_type[by_type["violations"] > 0]
    if d.empty:
        a.add(v.empty())
    else:
        growth = [(x - y) / y if y >= 30 else None for x, y in zip(d["violations"], d["violations_prev"], strict=True)]
        colors = [tk.ACCENT if g is not None and g > 0.2 else tk.GREY for g in growth]
        text = [f"{compact(x)}" + (f" · {g * 100:+.0f}%" if g is not None else "")
                for x, g in zip(d["violations"], growth, strict=True)]
        a.add(v.figure(ch.bar_h(d, "violation_type", "violations", colors=colors, text=text),
                       f"Violations by type; largest is {label(d.iloc[0]['violation_type'])}.",
                       click={"filter": "vtypes"}))

    b = v.Card("Risk distribution", help="Sellers by rule risk category (latest score). Not period-bound.")
    rd = ctx.data("RISK_DISTRIBUTION")
    if rd.empty:
        b.add(v.empty())
    else:
        cat = rd.groupby("rule_category", as_index=False)["sellers"].sum()
        cat["o"] = cat["rule_category"].map({x: i for i, x in enumerate(["low", "medium", "high", "critical"])})
        cat = cat.sort_values("o", ascending=False)
        total = cat["sellers"].sum()
        b.add(v.figure(ch.bar_h(cat, "rule_category", "sellers", colors=[tk.RISK[x] for x in cat["rule_category"]],
                                text=[f"{compact(x)} · {pct(x / total)}" for x in cat["sellers"]], sort=False),
                       f"Sellers by risk category; "
                       f"{compact(cat.loc[cat.rule_category == 'critical', 'sellers'].sum())} critical."))
    p.row(a, b)

    a = v.Card("Investigation status", help="Investigations started in the period by current status.")
    s = ctx.data("INVESTIGATION_STATUS")
    if s.empty:
        a.add(v.empty())
    else:
        a.add(v.figure(ch.bar_h(s, "investigation_status", "investigations",
                                colors=[tk.ACCENT if x == "escalated" else tk.GREY for x in s["investigation_status"]],
                                text=[compact(x) for x in s["investigations"]]),
                       "Investigations started in the period by status."))

    b = v.Card("Geographic analysis", help="Violations per 1,000 transactions by seller country in the period. "
               "Click a bar to list that country's riskiest sellers.")
    geo = ctx.data("GEO")
    geo = geo[geo["transactions"] > 0].copy()
    if geo.empty:
        b.add(v.empty())
    else:
        geo["per_1k"] = geo["violations"] / geo["transactions"] * 1000
        geo["hr"] = geo["high_risk"] / geo["sellers"]
        top = geo["per_1k"].max()
        b.add(v.figure(ch.bar_h(geo, "country", "per_1k", colors=[tk.ACCENT if x == top else tk.GREY for x in geo["per_1k"]],
                                text=[f"{x:.1f} · {pct(h)} high-risk" for x, h in zip(geo["per_1k"], geo["hr"], strict=True)],
                                hover="%{y}: %{x:.1f} violations per 1k transactions", labels=False),
                       f"Violations per 1,000 transactions by country; highest "
                       f"{geo.loc[geo.per_1k.idxmax(), 'country']}.",
                       click={"drill": "country", "slot": "ov_geo"}),
              v.slot("ov_geo"))
    p.row(a, b)
    return p.to_dict()


def drill_country(ctx: v.Ctx, value: str) -> list[dict]:
    countries = set(ctx.data("GEO")["country"].dropna())
    if value not in countries:
        return [v.empty("Unknown country")]
    sellers = ctx.data("DRILL_COUNTRY_SELLERS", country=value)
    return [v.note("top sellers by risk score", strong=value),
            v.table(sellers, f"Riskiest sellers in {value}.", height=260, config={
                "seller_id": "Seller", "seller_name": "Name", "rule_category": "Category", "review_priority": "Priority",
                "rule_score": col.progress("Score", min_value=0, max_value=100, format="%d"),
                "ml_probability": col.number("ML prob.", format="%.2f"),
                "violations": col.number("Violations", help="In the period")})]


DRILLS = {"country": drill_country}

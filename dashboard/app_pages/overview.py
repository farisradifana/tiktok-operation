"""Executive governance overview: what is the current overall health of the governance operation?"""
import streamlit as st

from dashboard.components import charts as ch
from dashboard.components import ui
from dashboard.metrics.logic import alerts, compact, label, partial_flags, pct, ratio
from dashboard.styles import tokens as tk

f = ui.filters()
ui.header("Executive overview", "What is the current overall health of the governance operation?", f)

k = ui.row("OVERVIEW_KPIS", f)
ap = ui.row("APPEAL_STATS", f)
by_type = ui.data("VIOLATIONS_BY_TYPE", f)

with st.grid(4, gap="small"):
    ui.kpi("total_sellers", k["sellers"])
    ui.kpi("total_products", k["products"])
    ui.kpi("total_transactions", k["txn"], k["txn_prev"], f=f)
    ui.kpi("total_violations", k["viol"], k["viol_prev"], f=f)
    ui.kpi("high_risk_sellers", k["high_risk"])
    ui.kpi("open_investigations", k["open_inv"])
    ui.kpi("enforcement_rate", ratio(k["enforced"], k["confirmed"]), ratio(k["enforced_prev"], k["confirmed_prev"]),
           f=f)
    ui.kpi("appeal_rate", ratio(k["appealed"], k["enf"]), ratio(k["appealed_prev"], k["enf_prev"]), f=f)

# ---- what needs attention ---------------------------------------------------------------------------------------
found = alerts(k, by_type, ap)
with ui.card("Operational alerts", help="Problem rules and thresholds: docs/DASHBOARD.md → Alerts."):
    if not found:
        ui.empty("No rule is breached", ":material/check_circle:")
    for i, a in enumerate(found):
        # Keyed rows: theme.css lays them out as one table (fixed badge column, divider lines between rows).
        with st.container(horizontal=True, vertical_alignment="center", gap="small", key=f"tt_alert_{i}"):
            st.badge(a.value, color="red" if a.level == "critical" else "orange",
                     icon=":material/error:" if a.level == "critical" else ":material/warning:")
            st.markdown(f"**{a.title}**", help=a.rule, width="stretch")
            st.page_link(f"app_pages/{a.page.replace('-', '_')}.py", label=a.action, icon=":material/arrow_forward:")

# ---- main view: trend -------------------------------------------------------------------------------------------
trend = ui.data("OVERVIEW_TREND", f)
with ui.card("Governance performance", help="Violations by review outcome per period, enforcement actions as a line. "
             "Lighter bars are periods the filter window cuts."):
    if trend.empty:
        ui.empty()
    else:
        part = partial_flags(trend["period"], f.grain, f.start, f.end)
        fig = ch.stacked(trend, "period", [("confirmed", "Confirmed", tk.ACCENT), ("dismissed", "Dismissed", tk.GREY_PALE),
                                           ("pending", "Pending review", tk.ACCENT_PALE)], partial=part, height=320)
        fig.add_scatter(x=trend["period"], y=trend["enforcements"], name="Enforcements", mode="lines+markers",
                        line=dict(color=tk.SECOND, width=2), marker=dict(size=4),
                        hovertemplate="%{x|%d %b %Y} · Enforcements: %{y:,}<extra></extra>")
        ui.chart(fig, f"Violations per {f.grain} by outcome with enforcement actions; latest period "
                      f"{compact(trend['confirmed'].iloc[-1])} confirmed.", "ov_trend")

# ---- breakdowns -------------------------------------------------------------------------------------------------
left, right = st.columns(2)
with left, ui.card("Violation distribution", help="Violations in the period by type. Orange: up more than 20% on a "
                   "base of at least 30. Click a bar to filter every page to that type."):
    d = by_type[by_type["violations"] > 0]
    if d.empty:
        ui.empty()
    else:
        growth = [(v - p) / p if p >= 30 else None for v, p in zip(d["violations"], d["violations_prev"], strict=True)]
        colors = [tk.ACCENT if g is not None and g > 0.2 else tk.GREY for g in growth]
        text = [f"{compact(v)}" + (f" · {g * 100:+.0f}%" if g is not None else "") for v, g in zip(d["violations"], growth, strict=True)]
        ev = ui.chart(ch.bar_h(d, "violation_type", "violations", colors=colors, text=text),
                      f"Violations by type; largest is {label(d.iloc[0]['violation_type'])}.", "ov_types", select=True)
        y = ui.picked(ev)
        if y:
            code = y.lower().replace(" ", "_")
            st.button(f"Filter to {y}", icon=":material/filter_alt:", key="ov_filter_type",
                      on_click=lambda c=code: st.session_state.update(vtypes=[c]))

with right, ui.card("Risk distribution", help="Sellers by rule risk category (latest score). Not period-bound."):
    rd = ui.data("RISK_DISTRIBUTION", f)
    if rd.empty:
        ui.empty()
    else:
        cat = rd.groupby("rule_category", as_index=False)["sellers"].sum()
        cat["o"] = cat["rule_category"].map({c: i for i, c in enumerate(["low", "medium", "high", "critical"])})
        cat = cat.sort_values("o", ascending=False)
        total = cat["sellers"].sum()
        ui.chart(ch.bar_h(cat, "rule_category", "sellers", colors=[tk.RISK[c] for c in cat["rule_category"]],
                          text=[f"{compact(v)} · {pct(v / total)}" for v in cat["sellers"]], sort=False),
                 f"Sellers by risk category; {compact(cat.loc[cat.rule_category == 'critical', 'sellers'].sum())} "
                 "critical.", "ov_risk")

left, right = st.columns(2)
with left, ui.card("Investigation status", help="Investigations started in the period by current status."):
    st_ = ui.data("INVESTIGATION_STATUS", f)
    if st_.empty:
        ui.empty()
    else:
        colors = [tk.ACCENT if s == "escalated" else (tk.GREY if s == "closed" else tk.GREY) for s in
                  st_["investigation_status"]]
        ui.chart(ch.bar_h(st_, "investigation_status", "investigations", colors=colors,
                          text=[compact(v) for v in st_["investigations"]]),
                 "Investigations started in the period by status.", "ov_inv")

with right, ui.card("Geographic analysis", help="Violations per 1,000 transactions by seller country in the period. "
                    "Click a bar to list that country's riskiest sellers."):
    geo = ui.data("GEO", f)
    geo = geo[geo["transactions"] > 0].copy()
    if geo.empty:
        ui.empty()
    else:
        geo["per_1k"] = geo["violations"] / geo["transactions"] * 1000
        geo["hr"] = geo["high_risk"] / geo["sellers"]
        top = geo["per_1k"].max()
        ev = ui.chart(ch.bar_h(geo, "country", "per_1k", colors=[tk.ACCENT if v == top else tk.GREY for v in geo["per_1k"]],
                               text=[f"{v:.1f} · {pct(h)} high-risk" for v, h in zip(geo["per_1k"], geo["hr"], strict=True)],
                               hover="%{y}: %{x:.1f} violations per 1k transactions", labels=False),
                      f"Violations per 1,000 transactions by country; highest {geo.loc[geo.per_1k.idxmax(), 'country']}.",
                      "ov_geo", select=True)
        country = ui.picked(ev)
        if country:
            sellers = ui.data("DRILL_COUNTRY_SELLERS", f, country=country)
            st.markdown(f"**{country}** · top sellers by risk score")
            ui.table(sellers, f"Riskiest sellers in {country}.", "ov_geo_sellers", height=260, config={
                "seller_id": "Seller", "seller_name": "Name", "rule_category": "Category", "review_priority": "Priority",
                "rule_score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d"),
                "ml_probability": st.column_config.NumberColumn("ML prob.", format="%.2f"),
                "violations": st.column_config.NumberColumn("Violations", help="In the period")})

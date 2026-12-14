"""Product compliance analytics: which categories and policies drive listing violations?"""
import streamlit as st

from dashboard.components import charts as ch
from dashboard.components import ui
from dashboard.metrics.logic import compact, label, partial_flags, ratio
from dashboard.styles import tokens as tk

f = ui.filters()
ui.header("Product compliance", "Which product categories and policies drive listing violations?", f)

cat = ui.data("PRODUCT_CATEGORY", f)
ap = ui.row("APPEAL_STATS", f)
listings, hr, viol, conf = (int(cat[c].sum()) for c in ("listings", "high_risk_listings", "violations", "confirmed"))

with st.grid(5, gap="small"):
    ui.kpi("listings", listings)
    ui.kpi("high_risk_listing_share", ratio(hr, listings))
    ui.kpi("violations_per_1k_listings", ratio(viol * 1000, listings), value=None if not listings else f"{viol * 1000 / listings:.1f}")
    ui.kpi("confirmed_violation_rate", ratio(conf, viol))
    ui.kpi("reversal_rate", ratio(ap.get("reversed"), ap.get("resolved")),
           ratio(ap.get("reversed_prev"), ap.get("resolved_prev")), f=f)

# ---- categories with drill-down ---------------------------------------------------------------------------------
cat = cat[cat["listings"] > 0].copy()
a, b = st.columns(2)
with a, ui.card("Product violation categories", help="Violations in the period per 1,000 listings of the category. "
                "Orange: top three. Click a bar for the category's most-flagged products."):
    if cat.empty:
        ui.empty()
        ev = None
    else:
        cat["per_1k"] = cat["violations"] / cat["listings"] * 1000
        top3 = set(cat.nlargest(3, "per_1k")["product_category"])
        ev = ui.chart(ch.bar_h(cat, "product_category", "per_1k",
                               colors=[tk.ACCENT if c in top3 else tk.GREY for c in cat["product_category"]],
                               text=[f"{v:.1f} · {compact(n)} violations" for v, n in zip(cat["per_1k"], cat["violations"], strict=True)],
                               hover="%{y}: %{x:.1f} per 1k listings", labels=False),
                      "Violations per 1,000 listings by product category.", "pc_cat", select=True)
with b, ui.card("High-risk categories", help="Share of listings in policy risk category high or restricted "
                "(fictional policy), and share removed or delisted."):
    if cat.empty:
        ui.empty()
    else:
        cat["hr_share"] = cat["high_risk_listings"] / cat["listings"]
        cat["rm_share"] = cat["removed"] / cat["listings"]
        d = cat.sort_values("hr_share")
        fig = ch.grouped_metrics(d, "product_category", [("hr_share", "High-risk listings", tk.WARN),
                                                         ("rm_share", "Removed or delisted", tk.GREY)],
                                 height=max(260, 44 * len(d)))
        fig.update_xaxes(range=[0, min(1.0, float(max(d["hr_share"].max(), d["rm_share"].max())) * 1.3)])
        ui.chart(fig, "High-risk and removed listing shares by category.", "pc_hr")

picked = ui.picked(ev) if ev is not None else None
if picked:
    code = next((c for c in cat["product_category"] if label(c) == picked or c == picked), picked)
    prod = ui.data("DRILL_CATEGORY_PRODUCTS", f, category=code)
    with ui.card(f"{label(code)} · most-flagged products", help="Products of the category with the most violations "
                 "in the period."):
        ui.table(prod, f"Most-flagged products in {label(code)}.", "pc_drill", height=280, config={
            "product_id": "Product", "product_name": "Name", "seller_id": "Seller", "listing_status": "Listing",
            "policy_risk_category": "Policy risk", "violations": "Violations", "confirmed": "Confirmed",
            "types": "Types"})

# ---- trends ---------------------------------------------------------------------------------------------------------
lt = ui.data("LISTING_TREND", f)
with ui.card("Listing compliance trends", help="New listings per period by current listing status."):
    if lt.empty:
        ui.empty()
    else:
        pv = lt.pivot_table(index="period", columns="listing_status", values="listings", aggfunc="sum",
                            fill_value=0).reset_index()
        part = partial_flags(pv["period"], f.grain, f.start, f.end)
        series = [(c, label(c), col) for c, col in (("active", tk.ACCENT), ("pending_review", tk.ACCENT_PALE),
                                                     ("delisted", tk.GREY), ("removed", tk.WARN)) if c in pv]
        ui.chart(ch.stacked(pv, "period", series, partial=part), "New listings per period by listing status.",
                 "pc_list")

tc = ui.data("TYPE_BY_CATEGORY", f)
with ui.card("Policy violation distribution", help="Violations in the period by type and product category."):
    if tc.empty:
        ui.empty()
    else:
        pv = tc.pivot_table(index="violation_type", columns="product_category", values="violations", aggfunc="sum",
                            fill_value=0)
        pv = pv.loc[pv.sum(axis=1).sort_values(ascending=False).index]
        ui.chart(ch.heatmap(pv), "Violations by type and product category.", "pc_heat")

a, b = st.columns(2)
with a, ui.card("Moderation outcomes", help="Enforcement actions in the period by type."):
    mo = ui.data("MODERATION_OUTCOMES", f)
    if mo.empty:
        ui.empty()
    else:
        t = mo.groupby("enforcement_type", as_index=False)["actions"].sum()
        severe = {"temporary_suspension", "permanent_ban", "fund_hold"}
        ui.chart(ch.bar_h(t, "enforcement_type", "actions",
                          colors=[tk.ACCENT if e in severe else tk.GREY for e in t["enforcement_type"]],
                          text=[compact(v) for v in t["actions"]]),
                 "Enforcement actions by type.", "pc_mod")
with b, ui.card("Appeal and reversal trends", help="Appeals filed per period by reviewer decision."):
    at = ui.data("APPEAL_TREND", f)
    if at.empty:
        ui.empty()
    else:
        part = partial_flags(at["period"], f.grain, f.start, f.end)
        ui.chart(ch.stacked(at, "period", [("upheld", "Upheld", tk.GREY_PALE), ("partial", "Partially overturned",
                                                                                tk.ACCENT_SOFT),
                                           ("overturned", "Overturned", tk.WARN), ("pending", "Pending", tk.ACCENT_PALE)],
                            partial=part),
                 "Appeals per period by decision.", "pc_appeal")

"""Product compliance analytics: which categories and policies drive listing violations?"""
from __future__ import annotations

from dashboard.components import charts as ch
from dashboard.metrics.logic import compact, label, partial_flags, ratio
from dashboard.styles import tokens as tk
from dashboard.web import view as v


def build(ctx: v.Ctx) -> dict:
    f = ctx.f
    p = v.Page("Product compliance", "Which product categories and policies drive listing violations?", f)
    cat = ctx.data("PRODUCT_CATEGORY")
    ap = ctx.row("APPEAL_STATS")
    listings, hr, viol, conf = (int(cat[c].sum()) for c in ("listings", "high_risk_listings", "violations", "confirmed"))

    p.kpis([
        v.kpi("listings", listings),
        v.kpi("high_risk_listing_share", ratio(hr, listings)),
        v.kpi("violations_per_1k_listings", ratio(viol * 1000, listings),
              value=None if not listings else f"{viol * 1000 / listings:.1f}"),
        v.kpi("confirmed_violation_rate", ratio(conf, viol)),
        v.kpi("reversal_rate", ratio(ap.get("reversed"), ap.get("resolved")),
              ratio(ap.get("reversed_prev"), ap.get("resolved_prev")), f=f),
    ], cols=5)

    # ---- categories with drill-down ------------------------------------------------------------------------------
    cat = cat[cat["listings"] > 0].copy()
    a = v.Card("Product violation categories", help="Violations in the period per 1,000 listings of the category. "
               "Orange: top three. Click a bar for the category's most-flagged products.")
    b = v.Card("High-risk categories", help="Share of listings in policy risk category high or restricted "
               "(fictional policy), and share removed or delisted.")
    if cat.empty:
        a.add(v.empty())
        b.add(v.empty())
    else:
        cat["per_1k"] = cat["violations"] / cat["listings"] * 1000
        top3 = set(cat.nlargest(3, "per_1k")["product_category"])
        a.add(v.figure(ch.bar_h(cat, "product_category", "per_1k",
                                colors=[tk.ACCENT if x in top3 else tk.GREY for x in cat["product_category"]],
                                text=[f"{x:.1f} · {compact(n)} violations" for x, n in zip(cat["per_1k"], cat["violations"], strict=True)],
                                hover="%{y}: %{x:.1f} per 1k listings", labels=False),
                       "Violations per 1,000 listings by product category.",
                       click={"drill": "category", "slot": "pc_drill"}))
        cat["hr_share"] = cat["high_risk_listings"] / cat["listings"]
        cat["rm_share"] = cat["removed"] / cat["listings"]
        d = cat.sort_values("hr_share")
        fig = ch.grouped_metrics(d, "product_category", [("hr_share", "High-risk listings", tk.WARN),
                                                         ("rm_share", "Removed or delisted", tk.GREY)],
                                 height=max(260, 44 * len(d)))
        fig.update_xaxes(range=[0, min(1.0, float(max(d["hr_share"].max(), d["rm_share"].max())) * 1.3)])
        b.add(v.figure(fig, "High-risk and removed listing shares by category."))
    p.row(a, b)
    p.add(v.slot("pc_drill"))

    # ---- trends --------------------------------------------------------------------------------------------------
    lt = ctx.data("LISTING_TREND")
    c = v.Card("Listing compliance trends", help="New listings per period by current listing status.")
    if lt.empty:
        c.add(v.empty())
    else:
        pv = lt.pivot_table(index="period", columns="listing_status", values="listings", aggfunc="sum",
                            fill_value=0).reset_index()
        part = partial_flags(pv["period"], f.grain, f.start, f.end)
        series = [(x, label(x), color) for x, color in (("active", tk.ACCENT), ("pending_review", tk.ACCENT_PALE),
                                                       ("delisted", tk.GREY), ("removed", tk.WARN)) if x in pv]
        c.add(v.figure(ch.stacked(pv, "period", series, partial=part), "New listings per period by listing status."))
    p.add(c)

    tc = ctx.data("TYPE_BY_CATEGORY")
    c = v.Card("Policy violation distribution", help="Violations in the period by type and product category.")
    if tc.empty:
        c.add(v.empty())
    else:
        pv = tc.pivot_table(index="violation_type", columns="product_category", values="violations", aggfunc="sum",
                            fill_value=0)
        pv = pv.loc[pv.sum(axis=1).sort_values(ascending=False).index]
        c.add(v.figure(ch.heatmap(pv), "Violations by type and product category."))
    p.add(c)

    a = v.Card("Moderation outcomes", help="Enforcement actions in the period by type.")
    mo = ctx.data("MODERATION_OUTCOMES")
    if mo.empty:
        a.add(v.empty())
    else:
        t = mo.groupby("enforcement_type", as_index=False)["actions"].sum()
        severe = {"temporary_suspension", "permanent_ban", "fund_hold"}
        a.add(v.figure(ch.bar_h(t, "enforcement_type", "actions",
                                colors=[tk.ACCENT if e in severe else tk.GREY for e in t["enforcement_type"]],
                                text=[compact(x) for x in t["actions"]]), "Enforcement actions by type."))
    b = v.Card("Appeal and reversal trends", help="Appeals filed per period by reviewer decision.")
    at = ctx.data("APPEAL_TREND")
    if at.empty:
        b.add(v.empty())
    else:
        part = partial_flags(at["period"], f.grain, f.start, f.end)
        b.add(v.figure(ch.stacked(at, "period", [("upheld", "Upheld", tk.GREY_PALE),
                                                 ("partial", "Partially overturned", tk.ACCENT_SOFT),
                                                 ("overturned", "Overturned", tk.WARN), ("pending", "Pending", tk.ACCENT_PALE)],
                                  partial=part), "Appeals per period by decision."))
    p.row(a, b)
    return p.to_dict()


def drill_category(ctx: v.Ctx, value: str) -> list[dict]:
    cats = list(ctx.data("PRODUCT_CATEGORY")["product_category"])
    code = next((x for x in cats if label(x) == value or x == value), None)
    if code is None:
        return [v.empty("Unknown category")]
    prod = ctx.data("DRILL_CATEGORY_PRODUCTS", category=code)
    c = v.Card(f"{label(code)} · most-flagged products", help="Products of the category with the most violations in "
               "the period.")
    c.add(v.table(prod, f"Most-flagged products in {label(code)}.", height=280, config={
        "product_id": "Product", "product_name": "Name", "seller_id": "Seller", "listing_status": "Listing",
        "policy_risk_category": "Policy risk", "violations": "Violations", "confirmed": "Confirmed", "types": "Types"}))
    return [c.to_dict()]


DRILLS = {"category": drill_category}

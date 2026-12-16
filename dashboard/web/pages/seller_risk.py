"""Seller risk intelligence: which sellers need review first, and why?"""
from __future__ import annotations

import pandas as pd

from dashboard.components import charts as ch
from dashboard.components import tables as col
from dashboard.filters import SELLER_ID
from dashboard.metrics.catalog import metric
from dashboard.metrics.logic import (
    compact,
    country_code,
    country_order,
    label,
    partial_flags,
    pct,
)
from dashboard.styles import tokens as tk
from dashboard.web import view as v


def _models(ctx: v.Ctx) -> tuple[dict, dict]:
    models = ctx.data_by("ACTIVE_MODELS").to_dict("records")
    rf = next((m for m in models if m["model_name"].startswith("random_forest")), {})
    iso = next((m for m in models if m["model_name"].startswith("isolation")), {})
    return rf, iso


def build(ctx: v.Ctx) -> dict:
    f = ctx.f
    p = v.Page("Seller risk", "Which sellers need review first, and why?", f)
    scores = ctx.data("SELLER_SCORES")
    rf, iso = _models(ctx)
    rf_test = (rf or {}).get("metrics", {}).get("test", {})

    p.kpis([
        v.kpi("high_risk_sellers", int(scores["rule_category"].isin(["high", "critical"]).sum())),
        v.kpi("p1_sellers", int((scores["review_priority"] == "P1").sum())),
        v.kpi("anomalous_sellers", int(scores["is_anomaly"].fillna(False).sum())),
        v.kpi("ml_precision", rf_test.get("precision")),
        v.kpi("ml_recall", rf_test.get("recall")),
    ], cols=5)

    # ---- ranking with drill-down ---------------------------------------------------------------------------------
    rank = ctx.data("SELLER_RANKING")
    c = v.Card("Risk ranking", help="Top 300 sellers by rule score, then ML probability. Select a row for the "
               "seller's history.")
    if rank.empty:
        c.add(v.empty())
    else:
        rank["is_anomaly"] = rank["is_anomaly"].fillna(False)
        c.add(v.table(rank, "Sellers ranked by risk score.", height=360, select={"drill": "seller", "slot": "sr_seller"},
                      keys=["seller_id"], config={
                          "seller_id": "Seller", "seller_name": "Name", "country": "Country",
                          "rule_category": col.text("Category"), "review_priority": "Priority",
                          "rule_score": col.progress("Score", min_value=0, max_value=100, format="%d"),
                          "ml_probability": col.progress("ML prob.", min_value=0.0, max_value=1.0, format="%.2f"),
                          "is_anomaly": col.check("Anomaly"),
                          "top_driver": col.text("Top driver"),
                          "period_violations": col.number("Violations", help="In the period"),
                          "confirmed_violation_count": col.number("Confirmed", help="All time"),
                          "enforcement_count": col.number("Enforcements", help="All time"),
                          "chargeback_rate": col.number("Chargeback", format="percent"),
                          "refund_rate": col.number("Refund", format="percent"),
                          "on_watchlist": col.check("Watchlist"),
                          "seller_status": "Status"}))
    p.add(c)
    p.add({"kind": "slot", "id": "sr_seller", "blocks": seller_card(ctx, f.seller) if f.seller else []})

    # ---- distribution and segmentation -----------------------------------------------------------------------------
    order = ["low", "medium", "high", "critical"]
    a = v.Card("Risk score distribution", help="Sellers per 5-point rule score bin, stacked by category. Log scale.")
    b = v.Card("Risk category segmentation", help="Share of sellers in the high or critical band by seller category "
               "and country.")
    if scores.empty:
        a.add(v.empty())
        b.add(v.empty())
    else:
        a.add(v.figure(ch.histogram(scores, "rule_score", "rule_category", tk.RISK, order),
                       "Rule score histogram; most sellers score low."))
        s = scores.assign(hr=scores["rule_category"].isin(["high", "critical"]).astype(float))
        pv = s.pivot_table(index="seller_category", columns="country", values="hr", aggfunc="mean")
        pv = pv[country_order(pv.columns)]
        b.add(v.figure(ch.heatmap(pv * 100, scale=tk.SEQ_WARN, fmt=".1f", xlabels=[country_code(x) for x in pv.columns],
                                  hover="%{y} · %{customdata}: %{z:.1f}% high-risk"),
                       "High-risk share by seller category and country."))
    p.row(a, b)

    a = v.Card("Repeat offenders", help="Sellers by confirmed violations up to the period end; bars show sellers, "
               "labels show the share enforced and restricted (banned or suspended).")
    rep = ctx.data("REPEAT_OFFENDERS")
    if rep.empty:
        a.add(v.empty())
    else:
        colors = [tk.ACCENT if x in ("5-9", "10+") else tk.GREY for x in rep["bucket"]]
        text = [f"{compact(n)} · {pct(e / n, 0)} enforced · {pct(r / n, 0)} restricted"
                for n, e, r in zip(rep["sellers"], rep["enforced"], rep["restricted"], strict=True)]
        a.add(v.figure(ch.bar_h(rep, "bucket", "sellers", colors=colors, text=text, sort=False, labels=False,
                                hover="%{y} confirmed violations: %{x:,} sellers"),
                       "Sellers by number of confirmed violations."))
    b = v.Card("Transaction anomaly trends", help="Refund, chargeback and failed-payment rates per period. Dotted: "
               "period cut by the filter window.")
    tt = ctx.data("TXN_TREND")
    if tt.empty:
        b.add(v.empty())
    else:
        part = partial_flags(tt["period"], f.grain, f.start, f.end)
        b.add(v.figure(ch.lines(tt, "period", [("refund_rate", "Refund", tk.ACCENT), ("chargeback_rate", "Chargeback", tk.WARN),
                                               ("failed_rate", "Failed payment", tk.GREY)], partial=part),
                       "Refund, chargeback and failed-payment rates over time."))
    p.row(a, b)

    # ---- ML detection performance ----------------------------------------------------------------------------------
    c = v.Card("ML detection performance", help="Held-out test split metrics of the active models (fictional labels). "
               "Random forest scores risk; isolation forest flags anomalies.")
    if not rf_test:
        c.add(v.empty("No active model"))
    else:
        rows = []
        for m in (rf, iso):
            t = (m or {}).get("metrics", {}).get("test", {})
            if t:
                rows.append({"model": label(m["model_name"]), "precision": t["precision"], "recall": t["recall"],
                             "f1": t["f1"], "pr_auc": t.get("pr_auc", 0)})
        c.add(v.cols([v.figure(ch.grouped_metrics(pd.DataFrame(rows), "model", [("precision", "Precision", tk.ACCENT),
                                                                                ("recall", "Recall", tk.ACCENT_SOFT),
                                                                                ("pr_auc", "PR AUC", tk.GREY)]),
                               "Precision, recall and PR AUC of the active models.")],
                     [v.figure(ch.confusion(rf_test["confusion_matrix"]),
                               f"Random forest confusion matrix at threshold {rf_test.get('threshold', 0):.2f}.")],
                     widths=[3, 2]))
    p.add(c)
    return p.to_dict()


def seller_card(ctx: v.Ctx, sid: str) -> list[dict]:
    """Profile, history and governance timeline of one seller (all time)."""
    c = v.Card(f"Seller {sid}", help="Seller violation history, enforcement timeline and transaction behaviour "
               "(all time).")
    prof = ctx.data_by("SELLER_PROFILE", sid=sid)
    if prof.empty:
        return [c.add(v.empty("Seller not found")).to_dict()]
    r = prof.iloc[0]
    tags = [(label(r["rule_category"]), {"critical": "red", "high": "orange"}.get(r["rule_category"], "gray")),
            (r["review_priority"], "gray"), (label(r["seller_status"]), "gray")]
    if r["on_watchlist"]:
        tags.append(("Watchlist", "orange"))
    c.add(v.badges(tags))
    c.add(v.tiles([v.tile("Rule score", f"{r['rule_score']:.0f}", metric("rule_score").help),
                   v.tile("ML probability", "—" if pd.isna(r["ml_probability"]) else f"{r['ml_probability']:.2f}"),
                   v.tile("Chargeback rate", pct(r["chargeback_rate"])),
                   v.tile("Confirmed violations", compact(r["confirmed_violation_count"]))], cols=4))
    hist = ctx.data_by("SELLER_VIOLATION_HISTORY", sid=sid)
    if hist.empty:
        left = [v.empty("No violations")]
    else:
        pv = hist.pivot_table(index="period", columns="violation_status", values="n", aggfunc="sum",
                              fill_value=0).reset_index()
        series = [(x, label(x), color) for x, color in (("confirmed", tk.ACCENT), ("dismissed", tk.GREY_PALE),
                                                       ("under_review", tk.ACCENT_PALE), ("open", tk.WARN)) if x in pv]
        left = [v.figure(ch.stacked(pv, "period", series, height=240), f"Monthly violations of {sid} by status.")]
    tx = ctx.data_by("SELLER_TXN", sid=sid)
    if tx.empty:
        right = [v.empty("No transactions")]
    else:
        right = [v.figure(ch.lines(tx, "period", [("refund_rate", "Refund", tk.ACCENT),
                                                  ("chargeback_rate", "Chargeback", tk.WARN)], height=240),
                          f"Monthly refund and chargeback rates of {sid}.")]
    c.add(v.cols(left, right))
    rec = ctx.data_by("SELLER_RECORDS", sid=sid)
    c.add(v.table(rec, f"Governance timeline of {sid}.", height=240, config={
        "ts": col.datetime("When", format="D MMM YYYY"), "kind": "Record", "ref": "ID", "detail": "Detail",
        "status": "Status"}))
    return [c.to_dict()]


def drill_seller(ctx: v.Ctx, value: str) -> list[dict]:
    if not SELLER_ID.match(value or ""):
        return [v.empty("Use a seller ID like S00025")]
    return seller_card(ctx, value)


DRILLS = {"seller": drill_seller}

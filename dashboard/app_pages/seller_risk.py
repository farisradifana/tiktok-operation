"""Seller risk intelligence: which sellers need review first, and why?"""
import pandas as pd
import streamlit as st

from dashboard.components import charts as ch
from dashboard.components import ui
from dashboard.metrics.logic import (
    compact,
    country_code,
    country_order,
    label,
    partial_flags,
    pct,
)
from dashboard.styles import tokens as tk

f = ui.filters()
ui.header("Seller risk", "Which sellers need review first, and why?", f)

scores = ui.data("SELLER_SCORES", f)
models = ui.data_by("ACTIVE_MODELS")
rf = next((m for m in models.to_dict("records") if m["model_name"].startswith("random_forest")), None)
iso = next((m for m in models.to_dict("records") if m["model_name"].startswith("isolation")), None)
rf_test = (rf or {}).get("metrics", {}).get("test", {})

with st.grid(5, gap="small"):
    ui.kpi("high_risk_sellers", int(scores["rule_category"].isin(["high", "critical"]).sum()))
    ui.kpi("p1_sellers", int((scores["review_priority"] == "P1").sum()))
    ui.kpi("anomalous_sellers", int(scores["is_anomaly"].fillna(False).sum()))
    ui.kpi("ml_precision", rf_test.get("precision"))
    ui.kpi("ml_recall", rf_test.get("recall"))

# ---- ranking with drill-down ------------------------------------------------------------------------------------
rank = ui.data("SELLER_RANKING", f)
with ui.card("Risk ranking", help="Top 300 sellers by rule score, then ML probability. Select a row for the seller's "
             "history."):
    if rank.empty:
        ui.empty()
        ev = None
    else:
        rank["is_anomaly"] = rank["is_anomaly"].fillna(False)
        ev = ui.table(rank, "Sellers ranked by risk score.", "sr_rank", select=True, height=360, config={
            "seller_id": "Seller", "seller_name": "Name", "country": "Country",
            "rule_category": st.column_config.TextColumn("Category"), "review_priority": "Priority",
            "rule_score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%d"),
            "ml_probability": st.column_config.ProgressColumn("ML prob.", min_value=0.0, max_value=1.0, format="%.2f"),
            "is_anomaly": st.column_config.CheckboxColumn("Anomaly"),
            "top_driver": st.column_config.TextColumn("Top driver"),
            "period_violations": st.column_config.NumberColumn("Violations", help="In the period"),
            "confirmed_violation_count": st.column_config.NumberColumn("Confirmed", help="All time"),
            "enforcement_count": st.column_config.NumberColumn("Enforcements", help="All time"),
            "chargeback_rate": st.column_config.NumberColumn("Chargeback", format="percent"),
            "refund_rate": st.column_config.NumberColumn("Refund", format="percent"),
            "on_watchlist": st.column_config.CheckboxColumn("Watchlist"),
            "seller_status": "Status"})

pick = ui.selected_row(ev, rank) if ev is not None else None
sid = (pick or {}).get("seller_id") or f.seller
if sid:
    prof = ui.data_by("SELLER_PROFILE", sid=sid)
    with ui.card(f"Seller {sid}", help="Seller violation history, enforcement timeline and transaction behaviour "
                 "(all time)."):
        if prof.empty:
            ui.empty("Seller not found")
        else:
            p = prof.iloc[0]
            with st.container(horizontal=True, gap="small"):
                st.badge(label(p["rule_category"]), color={"critical": "red", "high": "orange"}.get(p["rule_category"], "gray"))
                st.badge(p["review_priority"], color="gray")
                st.badge(label(p["seller_status"]), color="gray")
                if p["on_watchlist"]:
                    st.badge("Watchlist", color="orange", icon=":material/visibility:")
            with st.grid(4, gap="small"):
                st.metric("Rule score", f"{p['rule_score']:.0f}", border=True, help=ui.metric("rule_score").help)
                st.metric("ML probability", "—" if pd.isna(p["ml_probability"]) else f"{p['ml_probability']:.2f}",
                          border=True)
                st.metric("Chargeback rate", pct(p["chargeback_rate"]), border=True)
                st.metric("Confirmed violations", compact(p["confirmed_violation_count"]), border=True)
            a, b = st.columns(2)
            with a:
                hist = ui.data_by("SELLER_VIOLATION_HISTORY", sid=sid)
                if hist.empty:
                    ui.empty("No violations")
                else:
                    pv = hist.pivot_table(index="period", columns="violation_status", values="n", aggfunc="sum",
                                          fill_value=0).reset_index()
                    series = [(c, label(c), col) for c, col in (("confirmed", tk.ACCENT), ("dismissed", tk.GREY_PALE),
                                                                 ("under_review", tk.ACCENT_PALE), ("open", tk.WARN))
                              if c in pv]
                    ui.chart(ch.stacked(pv, "period", series, height=240), f"Monthly violations of {sid} by status.",
                             "sr_hist")
            with b:
                tx = ui.data_by("SELLER_TXN", sid=sid)
                if tx.empty:
                    ui.empty("No transactions")
                else:
                    ui.chart(ch.lines(tx, "period", [("refund_rate", "Refund", tk.ACCENT),
                                                     ("chargeback_rate", "Chargeback", tk.WARN)], height=240),
                             f"Monthly refund and chargeback rates of {sid}.", "sr_tx")
            rec = ui.data_by("SELLER_RECORDS", sid=sid)
            ui.table(rec, f"Governance timeline of {sid}.", "sr_records", height=240, config={
                "ts": st.column_config.DatetimeColumn("When", format="D MMM YYYY"), "kind": "Record", "ref": "ID",
                "detail": "Detail", "status": "Status"})

# ---- distribution and segmentation --------------------------------------------------------------------------------
order = ["low", "medium", "high", "critical"]
a, b = st.columns(2)
with a, ui.card("Risk score distribution", help="Sellers per 5-point rule score bin, stacked by category. Log scale."):
    if scores.empty:
        ui.empty()
    else:
        ui.chart(ch.histogram(scores, "rule_score", "rule_category", tk.RISK, order), "Rule score histogram; most "
                 "sellers score low.", "sr_histo")
with b, ui.card("Risk category segmentation", help="Share of sellers in the high or critical band by seller "
                "category and country."):
    if scores.empty:
        ui.empty()
    else:
        s = scores.assign(hr=scores["rule_category"].isin(["high", "critical"]).astype(float))
        pv = s.pivot_table(index="seller_category", columns="country", values="hr", aggfunc="mean")
        pv = pv[country_order(pv.columns)]  # A-Z, Unknown last; axis shows ISO codes, hover the full name
        ui.chart(ch.heatmap(pv * 100, scale=tk.SEQ_WARN, fmt=".1f", xlabels=[country_code(c) for c in pv.columns],
                            hover="%{y} · %{customdata}: %{z:.1f}% high-risk"),
                 "High-risk share by seller category and country.", "sr_seg")

a, b = st.columns(2)
with a, ui.card("Repeat offenders", help="Sellers by confirmed violations up to the period end; bars show sellers, "
                "labels show the share enforced and restricted (banned or suspended)."):
    rep = ui.data("REPEAT_OFFENDERS", f)
    if rep.empty:
        ui.empty()
    else:
        colors = [tk.ACCENT if b_ in ("5-9", "10+") else tk.GREY for b_ in rep["bucket"]]
        text = [f"{compact(n)} · {pct(e / n, 0)} enforced · {pct(r / n, 0)} restricted"
                for n, e, r in zip(rep["sellers"], rep["enforced"], rep["restricted"], strict=True)]
        ui.chart(ch.bar_h(rep, "bucket", "sellers", colors=colors, text=text, sort=False, labels=False,
                          hover="%{y} confirmed violations: %{x:,} sellers"),
                 "Sellers by number of confirmed violations.", "sr_repeat")
with b, ui.card("Transaction anomaly trends", help="Refund, chargeback and failed-payment rates per period. Dotted: "
                "period cut by the filter window."):
    tt = ui.data("TXN_TREND", f)
    if tt.empty:
        ui.empty()
    else:
        part = partial_flags(tt["period"], f.grain, f.start, f.end)
        ui.chart(ch.lines(tt, "period", [("refund_rate", "Refund", tk.ACCENT), ("chargeback_rate", "Chargeback", tk.WARN),
                                         ("failed_rate", "Failed payment", tk.GREY)], partial=part),
                 "Refund, chargeback and failed-payment rates over time.", "sr_txn")

# ---- ML detection performance ---------------------------------------------------------------------------------------
with ui.card("ML detection performance", help="Held-out test split metrics of the active models (fictional labels). "
             "Random forest scores risk; isolation forest flags anomalies."):
    if not rf_test:
        ui.empty("No active model")
    else:
        a, b = st.columns([3, 2])
        rows = []
        for m in (rf, iso):
            t = (m or {}).get("metrics", {}).get("test", {})
            if t:
                rows.append({"model": label(m["model_name"]), "precision": t["precision"], "recall": t["recall"],
                             "f1": t["f1"], "pr_auc": t.get("pr_auc", 0)})
        with a:
            ui.chart(ch.grouped_metrics(pd.DataFrame(rows), "model", [("precision", "Precision", tk.ACCENT),
                                                                      ("recall", "Recall", tk.ACCENT_SOFT),
                                                                      ("pr_auc", "PR AUC", tk.GREY)]),
                     "Precision, recall and PR AUC of the active models.", "sr_models")
        with b:
            ui.chart(ch.confusion(rf_test["confusion_matrix"]),
                     f"Random forest confusion matrix at threshold {rf_test.get('threshold', 0):.2f}.", "sr_cm")

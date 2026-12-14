"""Write structured entities as a realistic mix of source-system exports (one flat output folder)."""
from __future__ import annotations

import json
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np
import pandas as pd
import xlwt

from . import noise as N
from .entities import Tables


def _public(df: pd.DataFrame) -> pd.DataFrame:
    return df[[c for c in df.columns if not c.startswith("_")]].copy()


def _write_xls(path: Path, sheets: dict[str, pd.DataFrame]) -> None:
    wb = xlwt.Workbook(encoding="utf-8")
    for name, df in sheets.items():
        ws = wb.add_sheet(name[:31])
        for j, c in enumerate(df.columns):
            ws.write(0, j, str(c))
        for i, row in enumerate(df.itertuples(index=False), start=1):
            for j, v in enumerate(row):
                if v is None or (isinstance(v, float) and np.isnan(v)):
                    continue
                ws.write(i, j, v.item() if isinstance(v, np.generic) else v)
    wb.save(str(path))


def write_sellers(T: Tables, out: Path, rng, log: N.NoiseLog) -> None:
    s = _public(T.sellers).drop(columns=["country"])
    legacy_only = rng.random(len(s)) < 0.03
    overlap = (~legacy_only) & (rng.random(len(s)) < 0.03)

    # seller_master.xlsx (Seller Ops team, Excel date cells mostly)
    f = "seller_master.xlsx"
    m = s[~legacy_only].copy()
    m["seller_category"] = N.category_variants(m["seller_category"], 0.06, rng)
    m["registration_date"] = pd.to_datetime(m["registration_date"]).astype(object)
    txt = rng.random(len(m)) < 0.05  # some dates typed as text by hand
    m.loc[txt, "registration_date"] = N.fmt_dates(pd.to_datetime(m.loc[txt, "registration_date"]), "mdy")
    log.add(f, "text_dates:registration_date", txt.sum())
    m = N.missing(m, ["seller_location", "account_age_days"], 0.015, rng, log, f)
    m = N.duplicates(m, 0.012, rng, log, f, near_cols=["seller_name"])
    m.columns = ["Seller ID", "Seller Name", "Registration Date", "Location", "Category", "Status", "Verification", "Account Age (days)"]
    with pd.ExcelWriter(out / f, engine="openpyxl") as xw:
        m.to_excel(xw, sheet_name="Sellers", index=False)
        pd.DataFrame({"Note": [
            "Export from Seller Ops master sheet (fictional). Owner: Seller Risk team.",
            "Account Age is computed on export day and may be stale.",
            "Some registration dates were typed manually (MM/DD/YYYY).",
        ]}).to_excel(xw, sheet_name="README", index=False)
    log.add(f, "rows", len(m))

    # seller_onboarding_legacy.xls (old onboarding tool; different ids, names and date format)
    f = "seller_onboarding_legacy.xls"
    lg = s[legacy_only | overlap].copy()
    city_country = lg["seller_location"].str.split(", ", n=1, expand=True)
    legacy = pd.DataFrame({
        "SELLER_CODE": N.id_variants(lg["seller_id"], 0.6, rng),
        "SHOP_NAME": lg["seller_name"].str.upper(),
        "REG_DATE": N.fmt_dates(lg["registration_date"], "dmy"),
        "CITY": city_country[0], "COUNTRY": city_country[1],
        "CATEGORY": N.category_variants(lg["seller_category"], 0.5, rng),
        "STATUS": lg["seller_status"].str.upper(),
    })
    _write_xls(out / f, {"onboarding": legacy})
    log.add(f, "rows", len(legacy))
    log.add(f, "overlap_with_master", overlap.sum())

    # seller_verification.csv (KYC vendor feed)
    f = "seller_verification.csv"
    v = pd.DataFrame({
        "seller_ref": N.id_variants(s["seller_id"], 0.04, rng),
        "kyc_status": s["verification_status"].map(lambda x: x),
        "kyc_document": rng.choice(["business_license", "national_id", "tax_id", "passport"], len(s), p=[.45, .3, .2, .05]),
        "checked_at": N.mix_dates(pd.to_datetime(s["registration_date"]) + pd.to_timedelta(rng.integers(0, 30, len(s)), "D"), "iso_date", rng, 0.08, ("dmy", "text")),
    })
    variants = rng.random(len(v)) < 0.08
    v.loc[variants, "kyc_status"] = v.loc[variants, "kyc_status"].map(lambda x: rng.choice([x.upper(), x.title(), x + " "]))
    v = N.missing(v, ["kyc_status"], 0.01, rng, log, f)
    v = N.duplicates(v, 0.01, rng, log, f)
    v.to_csv(out / f, index=False)
    log.add(f, "rows", len(v))


def write_products(T: Tables, out: Path, rng, log: N.NoiseLog) -> None:
    p = _public(T.products)
    legacy = rng.random(len(p)) < 0.15

    f = "product_listing.json"
    j = p[~legacy].copy()
    j["product_category"] = N.category_variants(j["product_category"], 0.04, rng)
    j = N.duplicates(j, 0.008, rng, log, f)
    shops = []
    for sid, g in j.groupby("seller_id", sort=True):
        items = []
        for r in g.itertuples(index=False):
            price = None if rng.random() < 0.01 else {"amount": float(r.product_price), "currency": "USD"}
            items.append({
                "sku": r.product_id, "title": r.product_name, "category": r.product_category,
                "description": r.product_description, "status": r.listing_status, "price": price,
                "listed_at": pd.Timestamp(r.listing_date).strftime("%Y-%m-%dT00:00:00Z"),
                "risk_tier": r.policy_risk_category,
            })
        shops.append({"shop_id": sid, "listings": items})
    (out / f).write_text(json.dumps({
        "export_meta": {"system": "listing-service (fictional)", "exported_at": "2026-12-12T23:59:00Z", "record_type": "product_listing", "fictional": True},
        "shops": shops}, ensure_ascii=False), encoding="utf-8")
    log.add(f, "rows", len(j))

    f = "product_catalog_legacy.xls"
    x = p[legacy].copy()
    x = N.duplicates(x, 0.01, rng, log, f, near_cols=["product_name"])
    xl = pd.DataFrame({
        "ProdID": x["product_id"], "ShopID": N.id_variants(x["seller_id"], 0.2, rng), "Title": x["product_name"],
        "Cat": N.category_variants(x["product_category"], 0.4, rng), "Description": x["product_description"],
        "Status": x["listing_status"].str.title(), "Price": N.money(x["product_price"], "usd_symbol"),
        "Listed": N.fmt_dates(x["listing_date"], "mdy"), "RiskTier": x["policy_risk_category"].str.upper(),
    })
    xl = N.missing(xl, ["Price", "Description"], 0.01, rng, log, f)
    _write_xls(out / f, {"catalog": xl})
    log.add(f, "rows", len(xl))


def write_transactions(T: Tables, out: Path, rng, log: N.NoiseLog) -> None:
    t = T.transactions.copy()
    jun26 = (t["transaction_date"] >= "2026-06-01") & (t["transaction_date"] < "2026-07-01")
    backfill = jun26 & (rng.random(len(t)) < 0.25)
    also_csv = backfill & (rng.random(len(t)) < 0.15)  # overlap -> cross-source duplicates

    # SQL INSERT dump for a June-2026 payments backfill
    f = "payments_backfill_2026-06.sql"
    b = t[backfill]
    lines = [
        "-- Payments backfill export, June 2026 (fictional). Generated by finance-ops replay job.",
        "-- Contains orders missed by the nightly pipeline; some rows also exist in the quarterly CSV export.",
        "BEGIN;",
    ]
    for r in b.itertuples(index=False):
        rating = "NULL" if pd.isna(r.customer_rating) else str(int(r.customer_rating))
        lines.append(
            "INSERT INTO payments_backfill (txn_id, shop_id, sku, created_at, amount_usd, pay_status, refund_state, daily_txn_count, rating) "
            f"VALUES ('{r.transaction_id}', '{r.seller_id}', '{r.product_id}', '{pd.Timestamp(r.transaction_date):%Y-%m-%d %H:%M:%S}', "
            f"{r.order_value:.2f}, '{r.payment_status}', '{r.refund_status}', {r.transaction_frequency}, {rating});")
    lines.append("COMMIT;")
    (out / f).write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.add(f, "rows", len(b))
    log.add(f, "overlap_with_csv", also_csv.sum())

    csv = t[~backfill | also_csv].copy()
    q = csv["transaction_date"].dt.to_period("Q").astype(str)
    styles = {  # each quarterly export came from a slightly different pipeline version
        "2025Q1": dict(date="epoch", sep=",", dec=".", money=None),
        "2025Q2": dict(date="iso_space", sep=",", dec=".", money=None),
        "2025Q3": dict(date="dmy_hm", sep=";", dec=",", money="comma_decimal"),
        "2025Q4": dict(date="iso_space", sep=",", dec=".", money=None),
        "2026Q1": dict(date="iso_dt", sep=",", dec=".", money=None),
        "2026Q2": dict(date="iso_dt", sep=",", dec=".", money="usd_code"),
        "2026Q3": dict(date="iso_space", sep=",", dec=".", money=None),
        "2026Q4": dict(date="iso_space", sep=",", dec=".", money=None),
    }
    for qq, g in csv.groupby(q, sort=True):
        f = f"transactions_{qq}.csv"
        st = styles[qq]
        g = g.copy()
        g["transaction_date"] = N.fmt_dates(g["transaction_date"], st["date"])
        if st["money"]:
            g["order_value"] = N.money(g["order_value"], st["money"])
        g = N.missing(g, ["customer_rating"], 0.0, rng, log, f)
        g = N.missing(g, ["payment_status"], 0.004, rng, log, f)
        g = N.bad_dates(g, "transaction_date", 0.0015, rng, log, f)
        g = N.orphans(g, "product_id", "P", 6, 0.001, rng, log, f)
        neg = rng.random(len(g)) < 0.0008
        if st["money"] is None:
            g.loc[neg, "order_value"] = -g.loc[neg, "order_value"].astype(float)
            log.add(f, "negative_amount", neg.sum())
        g = N.duplicates(g, 0.01, rng, log, f)
        g.to_csv(out / f, index=False, sep=st["sep"])
        log.add(f, "rows", len(g))


def write_violations(T: Tables, out: Path, rng, log: N.NoiseLog) -> pd.DataFrame:
    v = _public(T.violations)
    brand = v["detection_source"] == "brand_report"
    manual = v["detection_source"] == "manual_review"

    f = "violation_detection_log.csv"
    a = v[~brand & ~manual].copy()
    a["violation_date"] = N.mix_dates(a["violation_date"], "iso_dt", rng, 0.03, ("iso_space", "dmy_hm"))
    a["violation_type"] = a["violation_type"].where(rng.random(len(a)) > 0.03, a["violation_type"].str.upper().str.replace("_", " "))
    a = N.bad_dates(a, "violation_date", 0.002, rng, log, f)
    a = N.orphans(a, "seller_id", "S", 5, 0.001, rng, log, f)
    a = N.missing(a, ["product_id"], 0.01, rng, log, f)
    a = N.duplicates(a, 0.012, rng, log, f)
    a.to_csv(out / f, index=False)
    log.add(f, "rows", len(a))

    f = "manual_review_findings.xlsx"
    m = v[manual].copy()
    m["violation_date"] = pd.to_datetime(m["violation_date"]).astype(object)
    m = N.duplicates(m, 0.01, rng, log, f)
    m.columns = ["Finding ID", "Seller", "Product", "Issue Type", "Severity", "Found Via", "Found On", "Status"]
    m["Issue Type"] = m["Issue Type"].str.replace("_", " ").str.title()
    with pd.ExcelWriter(out / f, engine="openpyxl") as xw:
        for yr, g in m.groupby(pd.to_datetime(m["Found On"]).dt.year):
            g.to_excel(xw, sheet_name=f"Findings {yr}", index=False)
    log.add(f, "rows", len(m))
    return v[brand].copy()  # brand-report violations are written as a PDF table by documents.py


def write_investigations(T: Tables, out: Path, rng, log: N.NoiseLog) -> None:
    f = "investigation_case_tracker.xlsx"
    i = T.investigations.copy()
    # conflicting duplicate cases: same violation investigated twice with a different outcome
    k = max(1, int(len(i) * 0.003))
    conf = i[i["investigation_status"] == "closed"].sample(n=min(k, (i["investigation_status"] == "closed").sum()), random_state=int(rng.integers(1 << 31))).copy()
    conf["investigation_id"] = [f"INV{x:06d}" for x in range(900001, 900001 + len(conf))]
    conf["investigation_result"] = conf["investigation_result"].map({"violation_confirmed": "no_violation"}).fillna("violation_confirmed")
    log.add(f, "conflicting_duplicate_case", len(conf))
    i = pd.concat([i, conf], ignore_index=True)
    i = N.duplicates(i, 0.008, rng, log, f)
    i["investigation_start"] = pd.to_datetime(i["investigation_start"]).astype(object)
    i["investigation_end"] = pd.to_datetime(i["investigation_end"]).astype(object)
    i = N.missing(i, ["investigator_id"], 0.01, rng, log, f)
    neg = rng.random(len(i)) < 0.001
    i.loc[neg, "processing_time_hours"] = -i.loc[neg, "processing_time_hours"]
    log.add(f, "negative_hours", neg.sum())
    i.columns = ["Case ID", "Violation Ref", "Investigator", "Opened", "Closed", "Status", "Outcome", "Hours Spent", "SLA"]
    with pd.ExcelWriter(out / f, engine="openpyxl") as xw:
        qkey = pd.to_datetime(i["Opened"]).dt.to_period("Q").astype(str)
        for qq, g in i.groupby(qkey, sort=True):
            g.sort_values("Opened").to_excel(xw, sheet_name=qq.replace("Q", "-Q"), index=False)
    log.add(f, "rows", len(i))

    f = "investigator_roster.csv"
    T.investigators[["investigator_id", "team", "hire_wave"]].to_csv(out / f, index=False)
    log.add(f, "rows", len(T.investigators))


def write_enforcement(T: Tables, out: Path, rng, log: N.NoiseLog) -> None:
    f = "enforcement_history.xml"
    e = _public(T.enforcement)
    e = N.duplicates(e, 0.01, rng, log, f)
    miss_v = rng.random(len(e)) < 0.005
    log.add(f, "missing:violation_id", miss_v.sum())
    alt = rng.random(len(e)) < 0.1
    parts = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<!-- Enforcement action history export (fictional portfolio simulation) -->',
             f'<enforcementHistory exported="2026-12-12T23:59:00" source="enforcement-console" count="{len(e)}">']
    for r, mv, al in zip(e.itertuples(index=False), miss_v, alt, strict=True):
        d = pd.Timestamp(r.enforcement_date)
        ds = d.strftime("%a, %d %b %Y %H:%M:%S +0000") if al else d.strftime("%Y-%m-%dT%H:%M:%S")
        vio = "" if mv else f"<violationRef>{r.violation_id}</violationRef>"
        parts.append(
            f'  <action id="{r.enforcement_id}" type="{r.enforcement_type}">'
            f"<seller>{r.seller_id}</seller>{vio}<issuedAt>{ds}</issuedAt>"
            f"<status>{r.enforcement_status}</status><reason>{escape(r.enforcement_reason)}</reason></action>")
    parts.append("</enforcementHistory>")
    (out / f).write_text("\n".join(parts) + "\n", encoding="utf-8")
    log.add(f, "rows", len(e))


def write_appeals(T: Tables, out: Path, rng, log: N.NoiseLog) -> None:
    f = "appeals_case_export.html"
    a = _public(T.appeals)
    a = N.duplicates(a, 0.008, rng, log, f)
    a["appeal_date"] = N.mix_dates(a["appeal_date"], "text", rng, 0.1, ("iso_date",))
    a["reviewer_decision"] = a["reviewer_decision"].fillna("—")
    a = N.missing(a, ["appeal_reason"], 0.01, rng, log, f)
    rows = "\n".join(
        "<tr>" + "".join(f"<td>{escape('' if v is None else str(v))}</td>" for v in r) + "</tr>"
        for r in a.itertuples(index=False))
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Appeals Desk - case export</title>
<style>body{{font-family:Arial}} table{{border-collapse:collapse}} td,th{{border:1px solid #999;padding:2px 6px}}</style></head>
<body>
<h1>Appeals Desk case export</h1>
<p class="banner">FICTIONAL - portfolio simulation. Exported 12 Dec 2026 from the appeals web console.</p>
<p>Dates are shown as entered in the console. "—" means no decision yet.</p>
<table id="appeals">
<thead><tr><th>Appeal #</th><th>Seller</th><th>Enforcement #</th><th>Filed</th><th>Seller Reason</th><th>Status</th><th>Decision</th></tr></thead>
<tbody>
{rows}
</tbody></table>
<footer>Total rows: {len(a)}</footer>
</body></html>"""
    (out / f).write_text(html, encoding="utf-8")
    log.add(f, "rows", len(a))


def write_operational_events(T: Tables, out: Path, rng, log: N.NoiseLog) -> None:
    f = "operational_events_stream.jsonl"
    o = T.operational_events.copy()
    o = N.duplicates(o, 0.01, rng, log, f)
    o = o.sort_values("event_timestamp", kind="stable")
    ms = rng.random(len(o)) < 0.4
    lines = []
    for r, m in zip(o.itertuples(index=False), ms, strict=True):
        ts = pd.Timestamp(r.event_timestamp)
        rec = {"eventId": r.event_id, "ts": int(ts.value // 10**6) if m else ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
               "process": r.process_name, "team": r.assigned_team, "durationMin": r.processing_time,
               "sla": r.sla_status, "automation": r.automation_status, "error": None if r.error_type == "none" else r.error_type}
        lines.append(json.dumps(rec))
    bad = rng.choice(len(lines), size=max(1, len(lines) // 10000), replace=False)
    for b in bad:  # truncated lines from a crashed log shipper
        lines[b] = lines[b][: len(lines[b]) // 2]
    log.add(f, "malformed_json_line", len(bad))
    (out / f).write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.add(f, "rows", len(lines))


def write_holdout_labels(T: Tables, out: Path, log: N.NoiseLog) -> None:
    f = "ml_holdout_seller_labels.csv"
    s = T.sellers[["seller_id", "_archetype"]].rename(columns={"_archetype": "true_archetype"})
    s["is_high_risk_truth"] = (s["true_archetype"] != "normal").astype(int)
    s.to_csv(out / f, index=False)
    log.add(f, "rows", len(s))
    f = "ml_holdout_violation_labels.csv"
    v = T.violations[["violation_id", "_is_true", "_decision_channel"]].rename(columns={"_is_true": "is_true_violation", "_decision_channel": "decision_channel"})
    v["is_true_violation"] = v["is_true_violation"].astype(int)
    v.to_csv(out / f, index=False)
    log.add(f, "rows", len(v))


def write_derived_reports(T: Tables, out: Path, rng, log: N.NoiseLog) -> None:
    """Team-made summary exports (reports, not source-of-truth records)."""
    t = T.transactions
    f = "transaction_anomaly_report.csv"
    g = t.groupby("seller_id").agg(txn_count=("transaction_id", "size"), max_daily_txn=("transaction_frequency", "max"),
                                   refund_rate=("refund_status", lambda s: (s != "none").mean()),
                                   chargeback_rate=("payment_status", lambda s: (s == "chargeback").mean()),
                                   avg_order_value=("order_value", "mean"))
    z = (g["max_daily_txn"] - g["max_daily_txn"].mean()) / g["max_daily_txn"].std()
    flag = g[(z > 3) | (g["refund_rate"] > 0.25) | (g["chargeback_rate"] > 0.08)].copy()
    flag["flag_reason"] = np.where(z[flag.index] > 3, "velocity_spike", np.where(flag["refund_rate"] > 0.25, "high_refund_rate", "chargeback_rate"))
    flag["report_week"] = "2026-W50"
    flag.round(4).reset_index().to_csv(out / f, index=False)
    log.add(f, "rows", len(flag))

    f = "weekly_governance_report_2026-W49.xlsx"
    v = T.violations
    wk = v[(v["violation_date"] >= "2026-11-30") & (v["violation_date"] < "2026-12-07")]
    i = T.investigations
    with pd.ExcelWriter(out / f, engine="openpyxl") as xw:
        pd.DataFrame({"Metric": ["New violations", "Confirmed", "Dismissed", "Open investigations (end of week)", "Investigation SLA met % (closed in week)"],
                      "Value": [len(wk), int((wk["violation_status"] == "confirmed").sum()), int((wk["violation_status"] == "dismissed").sum()),
                                int(i["investigation_status"].isin(["open", "in_progress"]).sum()),
                                round(100 * (i.loc[(i["investigation_end"] >= "2026-11-30") & (i["investigation_end"] < "2026-12-07"), "sla_status"] == "met").mean(), 1)]}
                     ).to_excel(xw, sheet_name="Summary", index=False)
        wk.groupby(["violation_type", "violation_severity"]).size().unstack(fill_value=0).to_excel(xw, sheet_name="By type")
        pd.DataFrame({"Note": ["FICTIONAL weekly report (portfolio simulation).", "Week 49: 30 Nov - 6 Dec 2026."]}).to_excel(xw, sheet_name="Notes", index=False)
    log.add(f, "rows", len(wk))

    f = "db_reference_tables.sql"
    from .config import SLA_HOURS, VIOLATION_TYPES
    from .entities import POLICY_REF
    sql = ["-- Reference tables dump from the governance config DB (fictional).",
           "CREATE TABLE ref_violation_type (code VARCHAR(40) PRIMARY KEY, policy_ref VARCHAR(60) NOT NULL);"]
    sql += [f"INSERT INTO ref_violation_type VALUES ('{c}', '{POLICY_REF[c]}');" for c in VIOLATION_TYPES]
    sql += ["CREATE TABLE ref_sla_target (severity VARCHAR(10) PRIMARY KEY, target_hours INT NOT NULL);"]
    sql += [f"INSERT INTO ref_sla_target VALUES ('{k}', {v});" for k, v in SLA_HOURS.items()]
    (out / f).write_text("\n".join(sql) + "\n", encoding="utf-8")
    log.add(f, "rows", len(VIOLATION_TYPES) + len(SLA_HOURS))

    # Content-sniffing cases: extension does not match content
    f = "seller_watchlist_vendor.xls"  # really an HTML table (classic "Excel" export from a web tool)
    top = T.sellers[T.sellers["_archetype"].isin(["fraud_ring", "repeat_offender"])].sample(frac=0.3, random_state=1)
    rows = "".join(f"<tr><td>{r.seller_id}</td><td>{escape(r.seller_name)}</td><td>{r.seller_location}</td></tr>" for r in top.itertuples())
    (out / f).write_text(f"<html><body><table><tr><th>Seller</th><th>Name</th><th>Location</th></tr>{rows}</table></body></html>", encoding="utf-8")
    log.add(f, "rows", len(top))

    f = "seller_notes.txt"  # really CSV
    notes = T.sellers.sample(n=min(300, len(T.sellers)), random_state=2)
    pd.DataFrame({"seller_id": notes["seller_id"], "note_date": "2026-11-28",
                  "reviewer_note": rng.choice(["Asked for supplier invoice", "Repeat listing of removed SKU", "Contact info in images",
                                               "Cleared after document check", "Linked device with another shop"], len(notes))}
                 ).to_csv(out / f, index=False)
    log.add(f, "rows", len(notes))

    f = "upload_template_empty.csv"  # header only: empty-dataset edge case
    (out / f).write_text("transaction_id,seller_id,product_id,transaction_date,order_value\n", encoding="utf-8")
    log.add(f, "rows", 0)


def write_all_structured(T: Tables, out: Path, rng, log: N.NoiseLog) -> pd.DataFrame:
    write_sellers(T, out, rng, log)
    write_products(T, out, rng, log)
    write_transactions(T, out, rng, log)
    brand = write_violations(T, out, rng, log)
    write_investigations(T, out, rng, log)
    write_enforcement(T, out, rng, log)
    write_appeals(T, out, rng, log)
    write_operational_events(T, out, rng, log)
    write_holdout_labels(T, out, log)
    write_derived_reports(T, out, rng, log)
    return brand

"""Unstructured / semi-structured documents built from the generated data (PDF, DOCX, TXT, HTML, EML)."""
from __future__ import annotations

import io
from email.message import EmailMessage
from email.utils import format_datetime
from html import escape
from pathlib import Path

import numpy as np
import pandas as pd
import pymupdf
from docx import Document
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .config import FICTIONAL_BANNER, SLA_HOURS
from .entities import Tables
from .noise import NoiseLog
from .policies import POLICIES, POLICY_UPDATE_2026, SOPS

_STY = getSampleStyleSheet()


# --------------------------------------------------------------------------- renderers
def _meta_lines(meta: dict) -> list[str]:
    return [f"{k}: {v}" for k, v in meta.items()]


def render_pdf(path: Path, title: str, meta: dict, sections, tables=None, landscape_mode=False) -> None:
    doc = SimpleDocTemplate(str(path), pagesize=landscape(A4) if landscape_mode else A4, title=title, author="Governance Simulation (fictional)")
    flow = [Paragraph(escape(title), _STY["Title"]), Paragraph(f"<i>{escape(FICTIONAL_BANNER)}</i>", _STY["Italic"])]
    flow += [Paragraph(escape(m), _STY["Normal"]) for m in _meta_lines(meta)] + [Spacer(1, 10)]
    for head, paras in sections:
        flow.append(Paragraph(escape(head), _STY["Heading2"]))
        flow += [Paragraph(escape(p), _STY["BodyText"]) for p in paras]
    for cap, df in (tables or []):
        flow += [Spacer(1, 8), Paragraph(escape(cap), _STY["Heading3"])]
        data = [list(map(str, df.columns))] + [[("" if pd.isna(v) else str(v)) for v in r] for r in df.itertuples(index=False)]
        t = Table(data, repeatRows=1)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                               ("FONTSIZE", (0, 0), (-1, -1), 7)]))
        flow.append(t)
    doc.build(flow)


def render_docx(path: Path, title: str, meta: dict, sections, tables=None) -> None:
    d = Document()
    d.add_heading(title, 0)
    d.add_paragraph(FICTIONAL_BANNER).italic = True
    for m in _meta_lines(meta):
        d.add_paragraph(m)
    for head, paras in sections:
        d.add_heading(head, level=1)
        for p in paras:
            d.add_paragraph(p)
    for cap, df in (tables or []):
        d.add_heading(cap, level=2)
        t = d.add_table(rows=1, cols=len(df.columns))
        t.style = "Table Grid"
        for j, c in enumerate(df.columns):
            t.rows[0].cells[j].text = str(c)
        for r in df.itertuples(index=False):
            cells = t.add_row().cells
            for j, v in enumerate(r):
                cells[j].text = "" if pd.isna(v) else str(v)
    d.save(str(path))


def render_html(path: Path, title: str, meta: dict, sections, tables=None) -> None:
    body = [f"<h1>{escape(title)}</h1>", f'<p class="banner"><em>{escape(FICTIONAL_BANNER)}</em></p>', "<ul>"]
    body += [f"<li>{escape(m)}</li>" for m in _meta_lines(meta)] + ["</ul>"]
    for head, paras in sections:
        body.append(f"<h2>{escape(head)}</h2>")
        body += [f"<p>{escape(p)}</p>" for p in paras]
    for cap, df in (tables or []):
        body.append(f"<h3>{escape(cap)}</h3>" + df.to_html(index=False, border=1, na_rep=""))
    path.write_text(f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{escape(title)}</title></head><body>{"".join(body)}</body></html>', encoding="utf-8")


def render_txt(path: Path, title: str, meta: dict, sections, tables=None) -> None:
    out = [FICTIONAL_BANNER, "", title.upper(), "=" * len(title)] + _meta_lines(meta) + [""]
    for head, paras in sections:
        out += [head, "-" * len(head)] + paras + [""]
    for cap, df in (tables or []):
        out += [cap, df.to_string(index=False), ""]
    path.write_text("\n".join(out), encoding="utf-8")


RENDER = {"pdf": render_pdf, "docx": render_docx, "html": render_html, "txt": render_txt}


# --------------------------------------------------------------------------- policies
def write_policies(out: Path, log: NoiseLog) -> None:
    for p in POLICIES + SOPS:
        meta = {"Policy code": p["code"], "Version": p["version"], "Effective date": p["effective"], "Status": "Active"}
        RENDER[p["fmt"]](out / p["file"], f'{p["code"]} {p["title"]}', meta, p["sections"])
        log.add(p["file"], "doc_type:policy", 1)
    (out / "policy_update_2026.txt").write_text(POLICY_UPDATE_2026.format(banner=FICTIONAL_BANNER), encoding="utf-8")
    log.add("policy_update_2026.txt", "doc_type:policy", 1)


# --------------------------------------------------------------------------- data-driven reports
def _month(df, col, m):
    d = pd.to_datetime(df[col])
    return df[(d >= m) & (d < pd.Timestamp(m) + pd.offsets.MonthBegin(1))]


def _seller_profile(T: Tables, sid: str) -> dict:
    s = T.sellers.set_index("seller_id").loc[sid]
    v = T.violations[T.violations["seller_id"] == sid]
    e = T.enforcement[T.enforcement["seller_id"] == sid]
    t = T.transactions[T.transactions["seller_id"] == sid]
    a = T.appeals[T.appeals["seller_id"] == sid]
    return {"s": s, "v": v, "e": e, "t": t, "a": a}


def write_investigation_reports(T: Tables, out: Path, rng, log: NoiseLog) -> list[str]:
    vc = T.violations[T.violations["violation_status"] == "confirmed"].groupby("seller_id").size()
    picks = ["S00025"] if "S00025" in set(T.sellers["seller_id"]) else []
    ranked = [s for s in vc.sort_values(ascending=False).index if s not in picks]
    fr = T.sellers.loc[T.sellers["_archetype"] == "fraud_ring", "seller_id"]
    picks += ranked[:3] + [x for x in fr.sample(n=min(1, len(fr)), random_state=3)]
    # one false-positive case: normal seller with dismissed violations
    normal_fp = T.violations[(T.violations["_archetype"] == "normal") & (T.violations["violation_status"] == "dismissed")]["seller_id"]
    if len(normal_fp):
        picks.append(normal_fp.iloc[0])
    files = []
    for sid in dict.fromkeys(picks):
        P = _seller_profile(T, sid)
        s, v, e, t, a = P["s"], P["v"], P["e"], P["t"], P["a"]
        inv = T.investigations[T.investigations["violation_id"].isin(v["violation_id"])]
        case = inv["investigation_id"].iloc[-1] if len(inv) else f"INV-ADHOC-{sid}"
        conf = v[v["violation_status"] == "confirmed"]
        refund = (t["refund_status"] != "none").mean() if len(t) else 0
        cb = (t["payment_status"] == "chargeback").mean() if len(t) else 0
        peak = int(t["transaction_frequency"].max()) if len(t) else 0
        types = conf["violation_type"].value_counts().head(4)
        type_txt = ", ".join(f"{k.replace('_', ' ')} ({n})" for k, n in types.items()) or "none confirmed"
        susp = len(conf) >= 5 or cb > 0.05 or peak > 15
        rec = ("Recommend temporary_suspension pending human approval (FP-ENF-09 s3)." if susp
               else "No enforcement recommended; close case and feed dismissal reasons back to the detection owner.")
        sections = [
            ("1. Seller overview", [f"{sid} '{s['seller_name']}', {s['seller_location']}, main category {s['seller_category']}. Registered {pd.Timestamp(s['registration_date']).date()}, verification status '{s['verification_status']}', current status '{s['seller_status']}'."]),
            ("2. Violation history", [f"{len(v)} violations recorded since Jan 2025, {len(conf)} confirmed, {int((v['violation_status'] == 'dismissed').sum())} dismissed. Main confirmed types: {type_txt}."]),
            ("3. Transaction review", [f"{len(t)} transactions, refund rate {refund:.1%}, chargeback rate {cb:.1%}, peak daily orders {peak}. Thresholds in FP-TXN-06 s3: refund > 25%, chargeback > 8%."]),
            ("4. Enforcement and appeals", [f"{len(e)} enforcement actions ({', '.join(e['enforcement_type'].value_counts().index[:3]) or 'none'}); {len(a)} appeals, {int((a['reviewer_decision'] == 'overturned').sum())} overturned."]),
            ("5. Findings", ["Confirmed: counts above are taken from case records.",
                             "Correlation, not proof: high refund or velocity figures can also come from campaigns.",
                             "Hypothesis: " + ("pattern is consistent with repeat or organised abuse." if susp else "flags look like automated false positives.")]),
            ("6. Recommendation", [rec, "Confidence: medium. Limitations: synthetic data; device and payment linkage not available in this dataset."]),
        ]
        tbl = conf[["violation_id", "violation_type", "violation_severity", "detection_source", "violation_date"]].tail(10).copy()
        tbl["violation_date"] = pd.to_datetime(tbl["violation_date"]).dt.strftime("%Y-%m-%d")
        f = f"investigation_report_{case}.docx"
        render_docx(out / f, f"Seller Investigation Report {case}", {"Seller": sid, "Prepared by": f"Investigator {rng.choice(T.investigators['investigator_id'])}", "Date": "2026-12-10"},
                    sections, [("Latest confirmed violations", tbl)])
        log.add(f, "doc_type:investigation_report", 1)
        files.append(f)
    return files


def write_monthly_reports(T: Tables, out: Path, log: NoiseLog) -> None:
    for m, fmt in (("2026-10-01", "pdf"), ("2026-11-01", "pdf")):
        v = _month(T.violations, "violation_date", m)
        prev = _month(T.violations, "violation_date", (pd.Timestamp(m) - pd.offsets.MonthBegin(1)).strftime("%Y-%m-%d"))
        i = _month(T.investigations, "investigation_start", m)
        ap = _month(T.appeals, "appeal_date", m)
        by_type = v.groupby("violation_type").size().rename("count").reset_index().sort_values("count", ascending=False)
        res = ap["reviewer_decision"].dropna()
        name = pd.Timestamp(m).strftime("%B %Y")
        sections = [
            ("Headline", [f"{len(v)} violations in {name} vs {len(prev)} the month before ({(len(v) / max(len(prev), 1) - 1):+.1%}).",
                          f"Investigations opened: {len(i)}; SLA met on closed cases: {(i['sla_status'] == 'met').sum() / max((i['investigation_status'] == 'closed').sum(), 1):.1%}.",
                          f"Appeals filed: {len(ap)}; overturned so far: {(res == 'overturned').mean() if len(res) else 0:.1%} of decided."]),
            ("Commentary", ["Beauty & Personal Care and Health & Supplements show more misleading-description flags after POL-2026-10 went live on 15 Oct 2026.",
                            "Reviewer capacity was below plan from October (see INC-2026-031); case start lag increased."]),
        ]
        f = f"monthly_governance_report_{m[:7]}.{fmt}"
        render_pdf(out / f, f"Monthly Governance Report - {name}", {"Prepared by": "Governance Analytics (fictional)", "Data cut": "2026-12-12"}, sections,
                   [("Violations by type", by_type)])
        log.add(f, "doc_type:operational_report", 1)

    for wk_start in pd.date_range("2026-11-02", "2026-11-30", freq="7D"):
        wk_end = wk_start + pd.Timedelta(days=7)
        o = T.operational_events[(T.operational_events["event_timestamp"] >= wk_start) & (T.operational_events["event_timestamp"] < wk_end)]
        tab = o.groupby("process_name").agg(events=("event_id", "size"), avg_minutes=("processing_time", "mean"),
                                            sla_met_pct=("sla_status", lambda s: round(100 * (s == "met").mean(), 1)),
                                            automated_pct=("automation_status", lambda s: round(100 * (s == "automated").mean(), 1))).round(1).reset_index()
        iso = wk_start.isocalendar()
        f = f"weekly_operations_report_{iso.year}-W{iso.week:02d}.html"
        worst = tab.sort_values("sla_met_pct").iloc[0]["process_name"] if len(tab) else "n/a"
        render_html(out / f, f"Weekly Operations Report {iso.year}-W{iso.week:02d}", {"Week": f"{wk_start.date()} to {(wk_end - pd.Timedelta(days=1)).date()}", "Owner": "Data Ops (fictional)"},
                    [("Summary", [f"{len(o)} process events. Lowest SLA attainment: {worst}.", "Appeal review and investigation case work remain the main bottlenecks."])],
                    [("Process performance", tab)])
        log.add(f, "doc_type:operational_report", 1)

    o = T.operational_events
    team = o.groupby("assigned_team").agg(events=("event_id", "size"), sla_met_pct=("sla_status", lambda s: round(100 * (s == "met").mean(), 1)),
                                          error_pct=("error_type", lambda s: round(100 * (s != "none").mean(), 1))).reset_index()
    sla = T.investigations.groupby(T.investigations["investigation_start"].dt.to_period("Q").astype(str))["sla_status"].apply(lambda s: round(100 * (s == "met").mean(), 1)).rename("inv_sla_met_pct").reset_index()
    render_pdf(out / "operational_sla_report.pdf", "Operational SLA Report 2025-2026", {"Prepared by": "Governance Analytics (fictional)", "SLA targets (h)": str(SLA_HOURS)},
               [("Notes", ["Investigation SLA is measured on active case hours (SOP-INV-03).", "Q4 2026 shows a drop linked to reviewer capacity (INC-2026-031)."])],
               [("Team SLA and errors", team), ("Investigation SLA by quarter", sla)])
    log.add("operational_sla_report.pdf", "doc_type:operational_report", 1)

    for m in ("2026-10-01", "2026-11-01"):
        v = _month(T.violations, "violation_date", m)
        p = T.products.set_index("product_id")
        cat = v.assign(cat=p.reindex(v["product_id"])["product_category"].to_numpy()).groupby(["cat", "violation_status"]).size().unstack(fill_value=0).reset_index()
        f = f"product_moderation_report_{m[:7]}.pdf"
        render_pdf(out / f, f"Product Moderation Report {m[:7]}", {"Owner": "Product Compliance (fictional)"},
                   [("Summary", [f"{len(v)} product-level flags reviewed. Removed listings are restored when appeals are overturned."])],
                   [("Outcome by category", cat)], landscape_mode=True)
        log.add(f, "doc_type:operational_report", 1)


def write_incidents_and_rca(T: Tables, out: Path, log: NoiseLog) -> None:
    i = T.investigations
    q = i.groupby(i["investigation_start"].dt.to_period("M").astype(str)).agg(cases=("investigation_id", "size"),
        avg_hours=("processing_time_hours", "mean"), sla_breached=("sla_status", lambda s: int((s == "breached").sum()))).round(1).tail(6).reset_index()
    render_docx(out / "operational_incident_report_INC-2026-031.docx", "Incident INC-2026-031: Reviewer capacity shortfall",
                {"Severity": "SEV-3", "Opened": "2026-10-03", "Status": "Monitoring", "Owner": "Trust & Safety Ops lead"},
                [("What happened", ["From 1 Oct 2026, 9 of 40 Trust & Safety reviewers moved to a temporary project. Queue intake did not drop."]),
                 ("Impact", ["Average investigation start lag rose about 2.5x and active case hours about 1.4x. SLA breaches increased."]),
                 ("Mitigation", ["Overflow to Product Compliance from 20 Oct; overtime approved for critical cases only."])],
                [("Investigations by start month", q)])
    log.add("operational_incident_report_INC-2026-031.docx", "doc_type:incident_report", 1)

    v = T.violations
    w = v[v["_rule_window"]]
    render_docx(out / "operational_incident_report_INC-2026-034.docx", "Incident INC-2026-034: claims-rule-v3 false positives",
                {"Severity": "SEV-3", "Opened": "2026-11-02", "Status": "Open", "Owner": "Product Compliance"},
                [("What happened", ["After POL-2026-10 went live on 15 Oct 2026, the keyword rule flagged many beauty and health listings without context."]),
                 ("Impact", [f"{len(w)} rule-window flags so far; {int((w['violation_status'] == 'dismissed').sum())} dismissed by reviewers."]),
                 ("Next steps", ["Ship claims-rule-v3.1 with phrase context (Jan 2027). Until then reviewers must read full sentences."])])
    log.add("operational_incident_report_INC-2026-034.docx", "doc_type:incident_report", 1)

    render_docx(out / "operational_incident_report_INC-2025-012.docx", "Incident INC-2025-012: Payments pipeline gap",
                {"Severity": "SEV-2", "Opened": "2025-06-18", "Status": "Closed"},
                [("What happened", ["The nightly payments job skipped some partitions. Orders were later replayed by a backfill job (see payments_backfill_2026-06.sql for the 2026 replay pattern)."]),
                 ("Data note", ["Backfill files can overlap the quarterly CSV exports. Deduplicate on transaction_id."])])
    log.add("operational_incident_report_INC-2025-012.docx", "doc_type:incident_report", 1)

    render_docx(out / "rca_investigation_backlog_2026-Q4.docx", "Root Cause Analysis: Investigation backlog Q4 2026",
                {"Method": "5 Whys + data review", "Date": "2026-12-05"},
                [("Problem", ["Open investigations older than SLA grew in Oct-Nov 2026."]),
                 ("Confirmed causes", ["Reviewer capacity reduced from 1 Oct (INC-2026-031).", "Extra intake from claims-rule-v3 flags from 15 Oct (INC-2026-034)."]),
                 ("Contributing factors", ["Four reviewers have case hours far above the team median.", "No auto-triage for low-severity claim flags."]),
                 ("Hypotheses to test", ["Auto-dismiss of 'negated keyword' flags could remove a large share of low-severity intake."]),
                 ("Actions", ["Restore staffing in Jan 2027; tune rule; add severity-based auto-triage with human sampling."])],
                [("Monthly investigation metrics", q)])
    log.add("rca_investigation_backlog_2026-Q4.docx", "doc_type:rca", 1)

    ap = T.appeals.merge(T.enforcement[["enforcement_id", "_violation_type", "_rule_window"]], on="enforcement_id")
    dec = ap.dropna(subset=["reviewer_decision"])
    tab = dec.groupby("_violation_type")["reviewer_decision"].apply(lambda s: round(100 * (s == "overturned").mean(), 1)).rename("overturn_pct").reset_index().rename(columns={"_violation_type": "violation_type"})
    render_pdf(out / "rca_appeal_reversal_spike_2026-11.pdf", "RCA: Appeal reversal rate, November 2026", {"Date": "2026-12-08"},
               [("Finding", ["Overturn rates are highest where automated keyword detection drives the decision.",
                             "Confirmed: rule-window appeals are overturned more often than others (see table).",
                             "Hypothesis: confirming flags without reading context is the main driver."])],
               [("Overturn rate by violation type (decided appeals)", tab)])
    log.add("rca_appeal_reversal_spike_2026-11.pdf", "doc_type:rca", 1)


def write_brand_report_pdf(brand: pd.DataFrame, out: Path, log: NoiseLog) -> None:
    f = "brand_protection_violation_report.pdf"
    b = brand[["violation_id", "seller_id", "product_id", "violation_type", "violation_severity", "violation_date", "violation_status"]].copy()
    b["violation_date"] = pd.to_datetime(b["violation_date"]).dt.strftime("%d %b %Y")
    b.columns = ["Report ID", "Seller", "SKU", "Issue", "Severity", "Reported", "Status"]
    render_pdf(out / f, "Brand Protection Programme - Rights-Owner Reports", {"Period": "Jan 2025 - Dec 2026", "Source": "brand_report"},
               [("About", ["Reports submitted by registered rights owners (fictional brands). Each row is a violation record."])],
               [("Reports", b)], landscape_mode=True)
    log.add(f, "rows", len(b))


# --------------------------------------------------------------------------- emails
def _eml(path: Path, frm: str, to: str, subject: str, body: str, date, reply_to_id: str | None = None, msg_id: str | None = None) -> None:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, to, subject
    m["Date"] = format_datetime(pd.Timestamp(date).to_pydatetime().replace(tzinfo=__import__("datetime").timezone.utc))
    m["Message-ID"] = msg_id or f"<{path.stem}@governance-sim.example>"
    if reply_to_id:
        m["In-Reply-To"] = reply_to_id
    m["X-Fictional"] = "portfolio-simulation"
    m.set_content(body + f"\n\n--\n{FICTIONAL_BANNER}\n")
    path.write_bytes(bytes(m))


def write_emails(T: Tables, out: Path, rng, log: NoiseLog) -> None:
    ap = T.appeals.merge(T.enforcement[["enforcement_id", "enforcement_type", "enforcement_reason"]], on="enforcement_id")
    sample = ap.sample(n=min(20, len(ap)), random_state=11)
    names = T.sellers.set_index("seller_id")["seller_name"]
    for r in sample.itertuples(index=False):
        slug = "".join(ch for ch in names[r.seller_id].lower() if ch.isalnum())[:20]
        f = f"seller_appeal_{r.appeal_id}.eml"
        body = (f"Hello Appeals Desk,\n\nWe appeal enforcement {r.enforcement_id} ({r.enforcement_type}) on our shop {r.seller_id}.\n"
                f"Reason given: {r.enforcement_reason}\n\nOur explanation: {r.appeal_reason}.\n"
                "We attach supporting documents and ask you to review the decision.\n\nRegards,\nShop owner")
        _eml(out / f, f"owner@{slug}.example", "appeals-desk@governance-sim.example", f"Appeal {r.appeal_id} - enforcement {r.enforcement_id}", body, r.appeal_date)
        log.add(f, "doc_type:email_appeal", 1)
        if r.reviewer_decision is not None and rng.random() < 0.5:
            f2 = f"appeal_decision_{r.appeal_id}.eml"
            _eml(out / f2, "appeals-desk@governance-sim.example", f"owner@{slug}.example", f"Re: Appeal {r.appeal_id} - decision",
                 f"Dear seller,\n\nYour appeal {r.appeal_id} has been reviewed. Decision: {r.reviewer_decision}.\n"
                 + ("The action has been reversed.\n" if r.reviewer_decision == "overturned" else "The action stays in place.\n") + "\nAppeals Desk",
                 pd.Timestamp(r.appeal_date) + pd.Timedelta(days=5), reply_to_id=f"<seller_appeal_{r.appeal_id}@governance-sim.example>")
            log.add(f2, "doc_type:email_appeal", 1)

    internal = [
        ("2026-10-06", "ts-ops-lead", "Queue lag after team move", "Team, from this week 9 reviewers are on the catalogue project. Critical cases first; low severity can wait. Expect SLA breaches on medium/low. Ref INC-2026-031."),
        ("2026-10-21", "product-compliance", "claims-rule-v3 flags", "The new claims rule fires on 'no whitening' and 'not a cure'. Please read the full sentence before confirming. We see many false positives in Beauty."),
        ("2026-11-04", "seller-risk", "Possible fraud ring", "Several new shops registered in 2026 show order bursts with high chargebacks and identical listings. Please escalate any case with daily orders > 15 to Seller Risk."),
        ("2026-11-12", "appeals-desk", "11.11 appeal surge", "Appeal volume doubled after 11.11. Fund-hold appeals prioritised. Average review time is above the 5-day target."),
        ("2026-11-18", "data-ops", "Duplicate payments rows", "Reminder: June 2026 backfill overlaps the Q2 CSV export. Dedup on transaction_id before reporting GMV."),
        ("2026-11-25", "automation-coe", "Auto-triage pilot results", "Pilot auto-triage on listing_review cut handling time by about 70% with no increase in error rate. Proposal: extend to violation_triage for low severity."),
        ("2026-12-02", "ts-ops-lead", "S00025 case", "S00025 again: new counterfeit flags on relisted SKUs. Investigation report requested before any suspension. Human approval needed per FP-ENF-09."),
        ("2026-12-09", "governance-analytics", "Weekly numbers W49", "Weekly report attached as weekly_governance_report_2026-W49.xlsx. Open investigations still above target."),
    ]
    for k, (d, who, subj, body) in enumerate(internal, 1):
        f = f"investigation_team_email_{d}_{k:02d}.eml"
        _eml(out / f, f"{who}@governance-sim.example", "trust-safety-all@governance-sim.example", subj, body, d)
        log.add(f, "doc_type:email_internal", 1)


def write_reviewer_feedback(T: Tables, out: Path, rng, log: NoiseLog) -> None:
    lines = [FICTIONAL_BANNER, "", "REVIEWER FEEDBACK LOG (free text, exported from the QA tool)", ""]
    comments = ["Keyword rule flagged 'no whitening agents' - dismissed.", "Invoice looked edited; escalated to Seller Risk.",
                "Same images as shop in another market; possible linked account.", "Category mapping wrong from bulk upload; dismissed.",
                "Seller fixed description within 1 hour; warning only.", "Too many low-severity claim flags today; queue blocked critical cases.",
                "Brand notice valid; listing removed.", "Refund pattern explained by campaign; no action."]
    sample = T.investigations.dropna(subset=["investigation_end"]).sample(n=min(80, len(T.investigations)), random_state=5)
    for r in sample.itertuples(index=False):
        lines.append(f"[{pd.Timestamp(r.investigation_end):%Y-%m-%d %H:%M}] {r.investigator_id} | {r.investigation_id} | {r.violation_id} | {rng.choice(comments)}")
    (out / "reviewer_feedback.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    log.add("reviewer_feedback.txt", "rows", len(sample))


# --------------------------------------------------------------------------- edge cases
def write_edge_cases(out: Path, log: NoiseLog) -> None:
    # 1. scanned PDF: page is an image only, text needs OCR
    src = pymupdf.open()
    pg = src.new_page()
    pg.insert_text((72, 100), "MODERATION NOTICE (scanned copy)\nSeller S00025 - listing P000123 removed\nReason: counterfeit (FP-IP-02 s3.1)\nDate: 2026-11-21\n\n" + FICTIONAL_BANNER[:60], fontsize=12)
    pix = pg.get_pixmap(dpi=110)
    scan = pymupdf.open()
    sp = scan.new_page(width=pg.rect.width, height=pg.rect.height)
    sp.insert_image(sp.rect, stream=pix.tobytes("png"))
    scan.save(str(out / "scanned_moderation_notice.pdf"))
    log.add("scanned_moderation_notice.pdf", "edge:image_only_pdf", 1)

    # 2. password-protected PDF (test fixture password documented in docs/DATA_GENERATION.md)
    enc = pymupdf.open()
    enc.new_page().insert_text((72, 100), "Restricted audit note. " + FICTIONAL_BANNER, fontsize=11)
    enc.save(str(out / "restricted_audit_report.pdf"), encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner-demo", user_pw="portfolio-demo")
    log.add("restricted_audit_report.pdf", "edge:encrypted_pdf", 1)

    # 3. corrupted xlsx (truncated zip)
    buf = io.BytesIO()
    pd.DataFrame({"Case ID": ["INV999001", "INV999002"], "Status": ["closed", "open"]}).to_excel(buf, index=False)
    raw = buf.getvalue()
    (out / "investigation_export_corrupted.xlsx").write_bytes(raw[: len(raw) // 2])
    log.add("investigation_export_corrupted.xlsx", "edge:corrupted_file", 1)

    # 4. unsupported proprietary format
    rng = np.random.default_rng(99)
    (out / "legacy_case_archive.dat").write_bytes(b"LCA1\x00\x02" + rng.integers(0, 256, 2048, dtype=np.uint8).tobytes())
    log.add("legacy_case_archive.dat", "edge:unsupported_format", 1)


def write_all_documents(T: Tables, out: Path, rng, log: NoiseLog, brand: pd.DataFrame) -> None:
    write_policies(out, log)
    write_investigation_reports(T, out, rng, log)
    write_monthly_reports(T, out, log)
    write_incidents_and_rca(T, out, log)
    write_brand_report_pdf(brand, out, log)
    write_emails(T, out, rng, log)
    write_reviewer_feedback(T, out, rng, log)
    write_edge_cases(out, log)

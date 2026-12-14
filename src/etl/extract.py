"""Per-source extractors. Each maps one source system's layout onto the canonical entity columns.

Contract: an extractor returns a list of Extracted(entity, df, rejected). `df` holds canonical columns,
`source_file`, `source_ref` (sheet/row/line/page) and `_issues` (';'-joined parse problems).
Dates and money are parsed here, because only the source knows its own format conventions.
SQL dumps are parsed as text, never executed.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd
import xlrd
from bs4 import BeautifulSoup
from defusedxml import ElementTree as SafeET

from .normalize import parse_dates, parse_money

ENTITY_COLUMNS = {
    "sellers": ["seller_id", "seller_name", "registration_date", "seller_location", "country", "seller_category",
                "seller_status", "verification_status", "account_age_days"],
    "products": ["product_id", "seller_id", "product_name", "product_category", "product_description", "listing_status",
                 "product_price", "listing_date", "policy_risk_category"],
    "transactions": ["transaction_id", "seller_id", "product_id", "transaction_date", "order_value", "payment_status",
                     "refund_status", "transaction_frequency", "customer_rating"],
    "violations": ["violation_id", "seller_id", "product_id", "violation_type", "violation_severity", "detection_source",
                   "violation_date", "violation_status"],
    "investigations": ["investigation_id", "violation_id", "investigator_id", "investigation_start", "investigation_end",
                       "investigation_status", "investigation_result", "processing_time_hours", "sla_status"],
    "enforcement": ["enforcement_id", "seller_id", "violation_id", "enforcement_type", "enforcement_date",
                    "enforcement_status", "enforcement_reason"],
    "appeals": ["appeal_id", "seller_id", "enforcement_id", "appeal_date", "appeal_reason", "appeal_status", "reviewer_decision"],
    "operational_events": ["event_id", "event_timestamp", "process_name", "assigned_team", "processing_time", "sla_status",
                           "automation_status", "error_type"],
    "investigators": ["investigator_id", "team", "hire_wave"],
    "seller_kyc_checks": ["seller_id", "kyc_status", "kyc_document", "checked_at"],
    "seller_watchlist": ["seller_id", "seller_name", "seller_location"],
    "seller_notes": ["seller_id", "note_date", "reviewer_note"],
    "ref_violation_type": ["code", "policy_ref"],
    "ref_sla_target": ["severity", "target_hours"],
    "ml_holdout_seller_labels": ["seller_id", "true_archetype", "is_high_risk_truth"],
    "ml_holdout_violation_labels": ["violation_id", "is_true_violation", "decision_channel"],
}


@dataclass
class Extracted:
    entity: str
    df: pd.DataFrame
    rejected: pd.DataFrame = field(default_factory=pd.DataFrame)


def _frame(entity: str, data: dict, file: str, refs) -> pd.DataFrame:
    df = pd.DataFrame(data)
    for c in ENTITY_COLUMNS[entity]:
        if c not in df:
            df[c] = None
    df = df[ENTITY_COLUMNS[entity]].copy()
    df["source_file"] = file
    df["source_ref"] = list(refs)
    df["_issues"] = ""
    return df


def flag(df: pd.DataFrame, mask, reason: str) -> None:
    mask = pd.Series(mask, index=df.index).fillna(False).astype(bool)
    df.loc[mask, "_issues"] = df.loc[mask, "_issues"] + reason + ";"


def _dates(df: pd.DataFrame, col: str, dayfirst: bool) -> None:
    parsed, bad = parse_dates(df[col], dayfirst)
    df[col] = parsed
    flag(df, bad, f"invalid_date:{col}")


def _money(df: pd.DataFrame, col: str) -> None:
    val, bad = parse_money(df[col])
    df[col] = val
    flag(df, bad, f"invalid_number:{col}")


def _numeric(df: pd.DataFrame, col: str) -> None:
    raw = df[col]
    val = pd.to_numeric(raw.astype(str).str.replace(",", ".", regex=False).str.strip(), errors="coerce")
    bad = raw.notna() & raw.astype(str).str.strip().ne("") & val.isna()
    df[col] = val
    flag(df, bad, f"invalid_number:{col}")


def _read_excel_sheets(path: Path) -> list[tuple[str, pd.DataFrame]]:
    sheets = pd.read_excel(path, sheet_name=None, dtype=object, engine="openpyxl")
    return list(sheets.items())


def _read_csv(path: Path) -> pd.DataFrame:
    head = path.read_text(encoding="utf-8", errors="replace").splitlines()[0]
    sep = max([",", ";", "\t", "|"], key=head.count)
    return pd.read_csv(path, sep=sep, dtype=str, keep_default_na=False, encoding="utf-8")


def _refs_rows(df: pd.DataFrame, prefix: str = "row") -> list[str]:
    return [f"{prefix}:{i + 2}" for i in range(len(df))]  # +2 = header row + 1-based


# ----------------------------------------------------------------------------- sellers
def seller_master(path: Path) -> list[Extracted]:
    frames = []
    for sheet, raw in _read_excel_sheets(path):
        if "Seller ID" not in raw.columns:
            continue  # README sheet
        df = _frame("sellers", {
            "seller_id": raw["Seller ID"], "seller_name": raw["Seller Name"], "registration_date": raw["Registration Date"],
            "seller_location": raw["Location"], "seller_category": raw["Category"], "seller_status": raw["Status"],
            "verification_status": raw["Verification"], "account_age_days": raw["Account Age (days)"],
        }, path.name, [f"{sheet}!{r}" for r in _refs_rows(raw)])
        frames.append(df)
    df = pd.concat(frames, ignore_index=True)
    _dates(df, "registration_date", dayfirst=False)  # hand-typed dates in this sheet are US style
    _numeric(df, "account_age_days")
    return [Extracted("sellers", df)]


def seller_onboarding_legacy(path: Path) -> list[Extracted]:
    book = xlrd.open_workbook(str(path))
    sh = book.sheet_by_index(0)
    hdr = [str(c) for c in sh.row_values(0)]
    raw = pd.DataFrame([sh.row_values(i) for i in range(1, sh.nrows)], columns=hdr, dtype=object)
    loc = raw["CITY"].astype(str).str.strip() + ", " + raw["COUNTRY"].astype(str).str.strip()
    df = _frame("sellers", {
        "seller_id": raw["SELLER_CODE"], "seller_name": raw["SHOP_NAME"].astype(str).str.strip().str.title(),
        "registration_date": raw["REG_DATE"], "seller_location": loc, "seller_category": raw["CATEGORY"],
        "seller_status": raw["STATUS"],
    }, path.name, [f"{sh.name}!{r}" for r in _refs_rows(raw)])
    _dates(df, "registration_date", dayfirst=True)
    return [Extracted("sellers", df)]


def seller_verification(path: Path) -> list[Extracted]:
    raw = _read_csv(path)
    df = _frame("seller_kyc_checks", {"seller_id": raw["seller_ref"], "kyc_status": raw["kyc_status"],
                                      "kyc_document": raw["kyc_document"], "checked_at": raw["checked_at"]},
                path.name, _refs_rows(raw))
    _dates(df, "checked_at", dayfirst=True)
    return [Extracted("seller_kyc_checks", df)]


# ----------------------------------------------------------------------------- products
def product_listing_json(path: Path) -> list[Extracted]:
    data = json.loads(path.read_text(encoding="utf-8"))
    rows, refs = [], []
    for si, shop in enumerate(data.get("shops", [])):
        for li, it in enumerate(shop.get("listings", [])):
            price = it.get("price") or {}
            rows.append({"product_id": it.get("sku"), "seller_id": shop.get("shop_id"), "product_name": it.get("title"),
                         "product_category": it.get("category"), "product_description": it.get("description"),
                         "listing_status": it.get("status"), "product_price": price.get("amount"),
                         "listing_date": it.get("listed_at"), "policy_risk_category": it.get("risk_tier"),
                         "_currency": price.get("currency")})
            refs.append(f"shops[{si}].listings[{li}]")
    raw = pd.DataFrame(rows)
    df = _frame("products", raw.drop(columns=["_currency"]), path.name, refs)
    flag(df, raw["_currency"].notna() & raw["_currency"].ne("USD"), "non_usd_currency")
    _money(df, "product_price")
    _dates(df, "listing_date", dayfirst=False)
    return [Extracted("products", df)]


def product_catalog_legacy(path: Path) -> list[Extracted]:
    book = xlrd.open_workbook(str(path))
    sh = book.sheet_by_index(0)
    hdr = [str(c) for c in sh.row_values(0)]
    raw = pd.DataFrame([sh.row_values(i) for i in range(1, sh.nrows)], columns=hdr, dtype=object)
    df = _frame("products", {
        "product_id": raw["ProdID"], "seller_id": raw["ShopID"], "product_name": raw["Title"], "product_category": raw["Cat"],
        "product_description": raw["Description"], "listing_status": raw["Status"], "product_price": raw["Price"],
        "listing_date": raw["Listed"], "policy_risk_category": raw["RiskTier"],
    }, path.name, [f"{sh.name}!{r}" for r in _refs_rows(raw)])
    _money(df, "product_price")
    _dates(df, "listing_date", dayfirst=False)  # legacy catalogue tool writes MM/DD/YYYY
    return [Extracted("products", df)]


# ----------------------------------------------------------------------------- transactions
def transactions_csv(path: Path) -> list[Extracted]:
    raw = _read_csv(path)
    df = _frame("transactions", {c: raw[c] for c in ENTITY_COLUMNS["transactions"] if c in raw}, path.name, _refs_rows(raw))
    _dates(df, "transaction_date", dayfirst=True)  # exports with slash dates use DD/MM/YYYY
    _money(df, "order_value")
    _numeric(df, "transaction_frequency")
    _numeric(df, "customer_rating")
    return [Extracted("transactions", df)]


_SQL_INSERT = re.compile(r"INSERT\s+INTO\s+(\w+)\s*(?:\(([^)]*)\))?\s*VALUES\s*\((.*)\)\s*;\s*$", re.I)
_SQL_TOKEN = re.compile(r"\s*(?:'((?:[^']|'')*)'|(NULL)|(-?\d+(?:\.\d+)?))\s*(?:,|$)", re.I)


def parse_sql_inserts(text: str) -> dict[str, list[tuple[int, list[str] | None, list]]]:
    """Parse single-row INSERT statements into python values. Text parsing only: nothing is executed."""
    out: dict[str, list] = {}
    for ln, line in enumerate(text.splitlines(), 1):
        m = _SQL_INSERT.match(line.strip())
        if not m:
            continue
        table, cols, vals = m.group(1), m.group(2), m.group(3)
        values, pos = [], 0
        while pos < len(vals):
            t = _SQL_TOKEN.match(vals, pos)
            if not t or t.end() == pos:
                values = None
                break
            s, null, num = t.groups()
            values.append(s.replace("''", "'") if s is not None else None if null else float(num) if "." in num else int(num))
            pos = t.end()
        out.setdefault(table, []).append((ln, [c.strip() for c in cols.split(",")] if cols else None, values))
    return out


def payments_backfill_sql(path: Path) -> list[Extracted]:
    parsed = parse_sql_inserts(path.read_text(encoding="utf-8"))
    rows, refs, bad = [], [], []
    rename = {"txn_id": "transaction_id", "shop_id": "seller_id", "sku": "product_id", "created_at": "transaction_date",
              "amount_usd": "order_value", "pay_status": "payment_status", "refund_state": "refund_status",
              "daily_txn_count": "transaction_frequency", "rating": "customer_rating"}
    for ln, cols, vals in parsed.get("payments_backfill", []):
        if vals is None or cols is None or len(cols) != len(vals):
            bad.append({"source_file": path.name, "source_ref": f"line:{ln}", "reject_reason": "unparseable_sql_row"})
            continue
        rows.append({rename.get(c, c): v for c, v in zip(cols, vals, strict=True)})
        refs.append(f"line:{ln}")
    df = _frame("transactions", pd.DataFrame(rows), path.name, refs)
    _dates(df, "transaction_date", dayfirst=True)
    _money(df, "order_value")
    _numeric(df, "transaction_frequency")
    _numeric(df, "customer_rating")
    return [Extracted("transactions", df, pd.DataFrame(bad))]


# ----------------------------------------------------------------------------- violations
def violation_log_csv(path: Path) -> list[Extracted]:
    raw = _read_csv(path)
    df = _frame("violations", {c: raw[c] for c in ENTITY_COLUMNS["violations"]}, path.name, _refs_rows(raw))
    _dates(df, "violation_date", dayfirst=True)
    return [Extracted("violations", df)]


def manual_review_xlsx(path: Path) -> list[Extracted]:
    frames = []
    for sheet, raw in _read_excel_sheets(path):
        frames.append(_frame("violations", {
            "violation_id": raw["Finding ID"], "seller_id": raw["Seller"], "product_id": raw["Product"],
            "violation_type": raw["Issue Type"], "violation_severity": raw["Severity"], "detection_source": raw["Found Via"],
            "violation_date": raw["Found On"], "violation_status": raw["Status"],
        }, path.name, [f"{sheet}!{r}" for r in _refs_rows(raw)]))
    df = pd.concat(frames, ignore_index=True)
    _dates(df, "violation_date", dayfirst=True)
    return [Extracted("violations", df)]


def pdf_table_rows(path: Path, header_first_word: str) -> tuple[list[str], list[tuple[str, list[str]]]]:
    """Layout-based table reader: groups words into rows by y, assigns them to header columns by x.

    Much faster than generic table detection on long reports. Returns (header, [(ref, cells)]).
    """
    import pymupdf

    header: list[str] = []
    out = []
    for pno, page in enumerate(pymupdf.open(path), 1):
        words = page.get_text("words")  # x0, y0, x1, y1, text, block, line, word
        lines: dict[float, list] = {}
        for w in words:
            lines.setdefault(round(w[1], 0), []).append(w)
        ys = sorted(lines)
        hy = next((y for y in ys if sorted(lines[y])[0][4] == header_first_word), None)
        if hy is None:
            continue
        hw = sorted(lines[hy])
        starts, names, prev_x1 = [], [], 0.0
        for w in hw:  # merge header words closer than 8pt into one column name
            if starts and w[0] - prev_x1 < 8:
                names[-1] += " " + w[4]
            else:
                starts.append(w[0] - 2)
                names.append(w[4])
            prev_x1 = w[2]
        header = header or names
        for y in ys:
            if y <= hy:
                continue
            cells = [""] * len(starts)
            for w in sorted(lines[y]):
                k = max(i for i, s in enumerate(starts) if w[0] >= s) if w[0] >= starts[0] else 0
                cells[k] = (cells[k] + " " + w[4]).strip()
            out.append((f"page:{pno}", cells))
    return header, out


def brand_report_pdf(path: Path) -> list[Extracted]:
    header, rows = pdf_table_rows(path, "Report")
    raw = pd.DataFrame([c for _, c in rows], columns=header)
    raw = raw[raw["Report ID"].str.match(r"^V\d+", na=False)]  # drop wrapped / footer lines
    refs = [rows[i][0] for i in raw.index]
    df = _frame("violations", {
        "violation_id": raw["Report ID"], "seller_id": raw["Seller"], "product_id": raw["SKU"], "violation_type": raw["Issue"],
        "violation_severity": raw["Severity"], "violation_date": raw["Reported"], "violation_status": raw["Status"],
    }, path.name, refs)
    df["detection_source"] = "brand_report"
    _dates(df, "violation_date", dayfirst=True)
    return [Extracted("violations", df)]


# ----------------------------------------------------------------------------- investigations
def investigation_tracker_xlsx(path: Path) -> list[Extracted]:
    frames = []
    for sheet, raw in _read_excel_sheets(path):
        frames.append(_frame("investigations", {
            "investigation_id": raw["Case ID"], "violation_id": raw["Violation Ref"], "investigator_id": raw["Investigator"],
            "investigation_start": raw["Opened"], "investigation_end": raw["Closed"], "investigation_status": raw["Status"],
            "investigation_result": raw["Outcome"], "processing_time_hours": raw["Hours Spent"], "sla_status": raw["SLA"],
        }, path.name, [f"{sheet}!{r}" for r in _refs_rows(raw)]))
    df = pd.concat(frames, ignore_index=True)
    _dates(df, "investigation_start", dayfirst=True)
    _dates(df, "investigation_end", dayfirst=True)
    _numeric(df, "processing_time_hours")
    return [Extracted("investigations", df)]


def investigator_roster(path: Path) -> list[Extracted]:
    raw = _read_csv(path)
    df = _frame("investigators", {c: raw[c] for c in ENTITY_COLUMNS["investigators"]}, path.name, _refs_rows(raw))
    _numeric(df, "hire_wave")
    return [Extracted("investigators", df)]


# ----------------------------------------------------------------------------- enforcement / appeals / events
def enforcement_xml(path: Path) -> list[Extracted]:
    root = SafeET.parse(str(path)).getroot()  # defusedxml blocks entity-expansion and external-entity attacks
    rows, refs = [], []
    for k, a in enumerate(root.iter("action"), 1):
        def t(tag, a=a):
            el = a.find(tag)
            return None if el is None else (el.text or "").strip()
        rows.append({"enforcement_id": a.get("id"), "enforcement_type": a.get("type"), "seller_id": t("seller"),
                     "violation_id": t("violationRef"), "enforcement_date": t("issuedAt"), "enforcement_status": t("status"),
                     "enforcement_reason": t("reason")})
        refs.append(f"action[{k}]")
    df = _frame("enforcement", pd.DataFrame(rows), path.name, refs)
    _dates(df, "enforcement_date", dayfirst=True)
    return [Extracted("enforcement", df)]


def appeals_html(path: Path) -> list[Extracted]:
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "lxml")
    table = soup.find("table", id="appeals")
    hdr = [th.get_text(strip=True) for th in table.find("thead").find_all("th")]
    body = [[td.get_text(strip=True) for td in tr.find_all("td")] for tr in table.find("tbody").find_all("tr")]
    raw = pd.DataFrame(body, columns=hdr)
    df = _frame("appeals", {
        "appeal_id": raw["Appeal #"], "seller_id": raw["Seller"], "enforcement_id": raw["Enforcement #"], "appeal_date": raw["Filed"],
        "appeal_reason": raw["Seller Reason"], "appeal_status": raw["Status"], "reviewer_decision": raw["Decision"],
    }, path.name, [f"tr:{i + 1}" for i in range(len(raw))])
    _dates(df, "appeal_date", dayfirst=True)
    return [Extracted("appeals", df)]


def operational_events_jsonl(path: Path) -> list[Extracted]:
    rows, refs, bad = [], [], []
    with path.open(encoding="utf-8") as fh:
        for ln, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                bad.append({"source_file": path.name, "source_ref": f"line:{ln}", "reject_reason": "malformed_json_line",
                            "raw": line[:200]})
                continue
            rows.append({"event_id": r.get("eventId"), "event_timestamp": r.get("ts"), "process_name": r.get("process"),
                         "assigned_team": r.get("team"), "processing_time": r.get("durationMin"), "sla_status": r.get("sla"),
                         "automation_status": r.get("automation"), "error_type": r.get("error") or "none"})
            refs.append(f"line:{ln}")
    df = _frame("operational_events", pd.DataFrame(rows), path.name, refs)
    df["event_timestamp"] = df["event_timestamp"].map(lambda x: None if x is None else str(x))
    _dates(df, "event_timestamp", dayfirst=True)
    _numeric(df, "processing_time")
    return [Extracted("operational_events", df, pd.DataFrame(bad))]


# ----------------------------------------------------------------------------- reference / side tables
def reference_sql(path: Path) -> list[Extracted]:
    parsed = parse_sql_inserts(path.read_text(encoding="utf-8"))
    out = []
    for table, cols in (("ref_violation_type", ["code", "policy_ref"]), ("ref_sla_target", ["severity", "target_hours"])):
        rows = [dict(zip(cols, v, strict=True)) for _, _, v in parsed.get(table, []) if v and len(v) == len(cols)]
        refs = [f"line:{ln}" for ln, _, v in parsed.get(table, []) if v and len(v) == len(cols)]
        out.append(Extracted(table, _frame(table, pd.DataFrame(rows, columns=cols), path.name, refs)))
    return out


def watchlist_html(path: Path) -> list[Extracted]:
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "lxml")
    rows = [[td.get_text(strip=True) for td in tr.find_all("td")] for tr in soup.find_all("tr")]
    rows = [r for r in rows if len(r) == 3]
    raw = pd.DataFrame(rows, columns=["seller_id", "seller_name", "seller_location"])
    return [Extracted("seller_watchlist", _frame("seller_watchlist", raw, path.name, [f"tr:{i + 2}" for i in range(len(raw))]))]


def seller_notes_csv(path: Path) -> list[Extracted]:
    raw = _read_csv(path)
    df = _frame("seller_notes", {c: raw[c] for c in ENTITY_COLUMNS["seller_notes"]}, path.name, _refs_rows(raw))
    _dates(df, "note_date", dayfirst=True)
    return [Extracted("seller_notes", df)]


def holdout_csv(entity: str):
    def _x(path: Path) -> list[Extracted]:
        raw = _read_csv(path)
        return [Extracted(entity, _frame(entity, {c: raw[c] for c in ENTITY_COLUMNS[entity]}, path.name, _refs_rows(raw)))]
    return _x


@dataclass
class SourceSpec:
    pattern: str            # regex on the file name
    formats: tuple          # accepted detected formats
    handler: object | None  # None = archive only (derived report)
    role: str               # entity | reference | holdout | derived_report


SOURCES = [
    SourceSpec(r"^seller_master\.xlsx$", ("xlsx",), seller_master, "entity"),
    SourceSpec(r"^seller_onboarding_legacy\.xls$", ("xls",), seller_onboarding_legacy, "entity"),
    SourceSpec(r"^seller_verification\.csv$", ("csv",), seller_verification, "reference"),
    SourceSpec(r"^product_listing\.json$", ("json",), product_listing_json, "entity"),
    SourceSpec(r"^product_catalog_legacy\.xls$", ("xls",), product_catalog_legacy, "entity"),
    SourceSpec(r"^transactions_\d{4}Q[1-4]\.csv$", ("csv",), transactions_csv, "entity"),
    SourceSpec(r"^payments_backfill_.*\.sql$", ("sql",), payments_backfill_sql, "entity"),
    SourceSpec(r"^violation_detection_log\.csv$", ("csv",), violation_log_csv, "entity"),
    SourceSpec(r"^manual_review_findings\.xlsx$", ("xlsx",), manual_review_xlsx, "entity"),
    SourceSpec(r"^brand_protection_violation_report\.pdf$", ("pdf",), brand_report_pdf, "entity"),
    SourceSpec(r"^investigation_case_tracker\.xlsx$", ("xlsx",), investigation_tracker_xlsx, "entity"),
    SourceSpec(r"^investigator_roster\.csv$", ("csv",), investigator_roster, "reference"),
    SourceSpec(r"^enforcement_history\.xml$", ("xml",), enforcement_xml, "entity"),
    SourceSpec(r"^appeals_case_export\.html$", ("html",), appeals_html, "entity"),
    SourceSpec(r"^operational_events_stream\.jsonl$", ("jsonl",), operational_events_jsonl, "entity"),
    SourceSpec(r"^db_reference_tables\.sql$", ("sql",), reference_sql, "reference"),
    SourceSpec(r"^seller_watchlist_vendor\.", ("html",), watchlist_html, "reference"),
    SourceSpec(r"^seller_notes\.", ("csv",), seller_notes_csv, "reference"),
    SourceSpec(r"^ml_holdout_seller_labels\.csv$", ("csv",), holdout_csv("ml_holdout_seller_labels"), "holdout"),
    SourceSpec(r"^ml_holdout_violation_labels\.csv$", ("csv",), holdout_csv("ml_holdout_violation_labels"), "holdout"),
    SourceSpec(r"^transaction_anomaly_report\.csv$", ("csv",), None, "derived_report"),
    SourceSpec(r"^weekly_governance_report_.*\.xlsx$", ("xlsx",), None, "derived_report"),
]
DOCUMENT_FORMATS = ("pdf", "docx", "html", "txt", "eml")


def match_source(name: str) -> SourceSpec | None:
    return next((s for s in SOURCES if re.search(s.pattern, name)), None)

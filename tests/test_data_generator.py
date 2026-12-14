"""Tests for the synthetic data generator (Phase 2). Runs at small scale into a temp folder."""
from __future__ import annotations

import email
import hashlib
import json
import re
import xml.etree.ElementTree as ET
import zipfile

import openpyxl
import pandas as pd
import pymupdf
import pytest
import xlrd
from bs4 import BeautifulSoup
from docx import Document

from src.data_generator.__main__ import run
from src.data_generator.config import FICTIONAL_BANNER, GeneratorConfig
from src.data_generator.entities import generate_tables

SCALE = 0.02
REQUIRED_EXT = {".pdf", ".xlsx", ".xls", ".csv", ".json", ".txt", ".eml", ".docx", ".html", ".xml", ".sql"}


@pytest.fixture(scope="session")
def tables():
    return generate_tables(GeneratorConfig(scale=SCALE))


@pytest.fixture(scope="session")
def generated(tmp_path_factory):
    out = tmp_path_factory.mktemp("raw")
    man = out.parent / "manifest.json"
    result = run(out, seed=20261213, scale=SCALE, force=False, manifest=man)
    return out, result


# ----------------------------------------------------------------------------- entity level
def test_counts_match_targets(tables):
    cfg = GeneratorConfig(scale=SCALE)
    for k in cfg.targets:
        assert len(getattr(tables, k)) == cfg.n(k), k


@pytest.mark.parametrize("name,pk", [("sellers", "seller_id"), ("products", "product_id"), ("transactions", "transaction_id"),
                                     ("violations", "violation_id"), ("investigations", "investigation_id"),
                                     ("enforcement", "enforcement_id"), ("appeals", "appeal_id"), ("operational_events", "event_id")])
def test_primary_keys_unique(tables, name, pk):
    assert getattr(tables, name)[pk].is_unique


def test_referential_integrity(tables):
    T = tables
    sid, pid, vid, eid = set(T.sellers.seller_id), set(T.products.product_id), set(T.violations.violation_id), set(T.enforcement.enforcement_id)
    assert set(T.products.seller_id) <= sid
    assert set(T.transactions.product_id) <= pid and set(T.transactions.seller_id) <= sid
    assert set(T.violations.product_id) <= pid
    assert set(T.investigations.violation_id) <= vid
    assert set(T.enforcement.violation_id) <= vid
    assert set(T.appeals.enforcement_id) <= eid
    # product belongs to the seller named on the transaction / violation
    owner = T.products.set_index("product_id")["seller_id"]
    assert (owner.loc[T.transactions.product_id].to_numpy() == T.transactions.seller_id.to_numpy()).all()
    assert (owner.loc[T.violations.product_id].to_numpy() == T.violations.seller_id.to_numpy()).all()


def test_chronology(tables):
    T = tables
    p = T.products.merge(T.sellers[["seller_id", "registration_date"]], on="seller_id")
    assert (p.listing_date >= p.registration_date).all()
    t = T.transactions.merge(T.products[["product_id", "listing_date"]], on="product_id")
    assert (t.transaction_date >= t.listing_date).all()
    i = T.investigations.merge(T.violations[["violation_id", "violation_date"]], on="violation_id")
    assert (i.investigation_start >= i.violation_date).all()
    closed = i.investigation_end.notna()
    assert (i.loc[closed, "investigation_end"] >= i.loc[closed, "investigation_start"]).all()
    e = T.enforcement.merge(T.violations[["violation_id", "violation_date"]], on="violation_id")
    assert (e.enforcement_date >= e.violation_date).all()
    a = T.appeals.merge(T.enforcement[["enforcement_id", "enforcement_date"]], on="enforcement_id")
    assert (a.appeal_date >= a.enforcement_date).all()
    as_of = pd.Timestamp("2026-12-13")
    for df, col in [(T.transactions, "transaction_date"), (T.violations, "violation_date"), (T.appeals, "appeal_date")]:
        assert (df[col] < as_of).all(), col


def test_status_consistency(tables):
    T = tables
    i = T.investigations
    assert i.loc[i.investigation_status.isin(["open", "in_progress"]), "investigation_result"].isna().all()
    assert i.loc[i.investigation_status == "closed", "investigation_result"].notna().all()
    assert i.loc[i.investigation_end.isna(), "processing_time_hours"].isna().all()
    a = T.appeals
    assert a.loc[a.appeal_status == "resolved", "reviewer_decision"].notna().all()
    assert a.loc[a.appeal_status != "resolved", "reviewer_decision"].isna().all()
    over = set(a.loc[a.reviewer_decision == "overturned", "enforcement_id"])
    assert (T.enforcement.loc[T.enforcement.enforcement_id.isin(over), "enforcement_status"] == "reversed").all()


def test_realistic_distributions(tables):
    T = tables
    arch = T.sellers._archetype.value_counts(normalize=True)
    assert 0.75 < arch["normal"] < 0.9  # not every record is abnormal
    assert 0.0 < (T.violations.violation_status == "dismissed").mean() < 0.5  # false positives exist
    assert 0.0 < (T.investigations.sla_status == "breached").mean() < 0.5
    assert 0.0 < (T.appeals.reviewer_decision == "overturned").mean() < 0.5


def test_s00025_is_repeat_offender():
    T = generate_tables(GeneratorConfig(scale=0.01))
    assert T.sellers.set_index("seller_id").loc["S00025", "_archetype"] == "repeat_offender"


def test_deterministic():
    def h(T):
        return hashlib.sha256(pd.util.hash_pandas_object(T.violations.drop(columns=["_decided_at"]), index=False).values.tobytes()).hexdigest()
    a = generate_tables(GeneratorConfig(scale=0.01, seed=7))
    b = generate_tables(GeneratorConfig(scale=0.01, seed=7))
    c = generate_tables(GeneratorConfig(scale=0.01, seed=8))
    assert h(a) == h(b) != h(c)


# ----------------------------------------------------------------------------- file level
def test_flat_folder_and_formats(generated):
    out, result = generated
    assert not any(p.is_dir() for p in out.iterdir()), "output must be one flat folder"
    assert REQUIRED_EXT <= set(result["files_by_extension"])
    empty = [p.name for p in out.iterdir() if p.stat().st_size == 0]
    assert empty == []


def test_structured_files_readable(generated):
    out, _ = generated
    wb = openpyxl.load_workbook(out / "seller_master.xlsx", read_only=True)
    assert "Sellers" in wb.sheetnames
    xl = xlrd.open_workbook(str(out / "product_catalog_legacy.xls"))
    assert xl.sheet_by_index(0).nrows > 1
    js = json.loads((out / "product_listing.json").read_text(encoding="utf-8"))
    assert js["export_meta"]["fictional"] is True and js["shops"]
    root = ET.parse(out / "enforcement_history.xml").getroot()
    assert len(root.findall("action")) > 0
    soup = BeautifulSoup((out / "appeals_case_export.html").read_text(encoding="utf-8"), "lxml")
    assert len(soup.select("#appeals tbody tr")) > 0
    sql = (out / "payments_backfill_2026-06.sql").read_text(encoding="utf-8")
    assert sql.count("INSERT INTO payments_backfill") > 0
    lines = (out / "operational_events_stream.jsonl").read_text(encoding="utf-8").splitlines()
    bad = 0
    for ln in lines:
        try:
            json.loads(ln)
        except json.JSONDecodeError:
            bad += 1
    assert 0 < bad < len(lines) * 0.01


def test_transaction_ids_reconcile_across_sources(generated, tables):
    out, _ = generated
    ids = set()
    for f in out.glob("transactions_*.csv"):
        sep = ";" if "2025Q3" in f.name else ","
        ids |= set(pd.read_csv(f, sep=sep, usecols=["transaction_id"], dtype=str)["transaction_id"])
    ids |= set(re.findall(r"VALUES \('(T\d+)'", (out / "payments_backfill_2026-06.sql").read_text(encoding="utf-8")))
    assert ids == set(tables.transactions.transaction_id)


def test_epoch_dates_are_real_timestamps(generated):
    out, _ = generated
    t = pd.read_csv(out / "transactions_2025Q1.csv", dtype=str)["transaction_date"]
    num = pd.to_numeric(t, errors="coerce").dropna()
    assert len(num) > 0
    d = pd.to_datetime(num, unit="s")
    assert d.min() >= pd.Timestamp("2025-01-01") and d.max() < pd.Timestamp("2025-04-01")


def test_documents_have_content_and_banner(generated):
    out, _ = generated
    for f in out.glob("*.pdf"):
        if f.name in {"scanned_moderation_notice.pdf", "restricted_audit_report.pdf"}:
            continue
        text = "".join(pg.get_text() for pg in pymupdf.open(f))
        assert len(text) > 200 and "FICTIONAL" in text, f.name
    for f in out.glob("*.docx"):
        text = "\n".join(p.text for p in Document(f).paragraphs)
        assert len(text) > 200 and FICTIONAL_BANNER in text, f.name
    for f in out.glob("*.eml"):
        msg = email.message_from_bytes(f.read_bytes())
        assert msg["Subject"] and "FICTIONAL" in msg.get_payload(decode=True).decode()


def test_edge_cases_present(generated):
    out, _ = generated
    scan = pymupdf.open(out / "scanned_moderation_notice.pdf")
    assert scan[0].get_text().strip() == "" and scan[0].get_images()  # needs OCR
    enc = pymupdf.open(out / "restricted_audit_report.pdf")
    assert enc.needs_pass
    with pytest.raises((zipfile.BadZipFile, OSError, KeyError)):
        openpyxl.load_workbook(out / "investigation_export_corrupted.xlsx")
    assert (out / "legacy_case_archive.dat").read_bytes()[:4] == b"LCA1"
    assert (out / "seller_watchlist_vendor.xls").read_text(encoding="utf-8").lstrip().startswith("<html")


def test_manifest_written_outside_output(generated):
    out, result = generated
    assert (out.parent / "manifest.json").exists()
    assert result["clean_total"] == sum(result["clean_entity_counts"].values())
    assert result["noise"]["enforcement_history.xml"]["rows"] > 0

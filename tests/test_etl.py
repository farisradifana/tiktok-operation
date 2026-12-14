"""ETL tests: unit tests for normalisers/parsers and an end-to-end run on a small generated dataset."""
from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path

import pandas as pd
import pytest
from defusedxml import EntitiesForbidden

from src.data_generator.__main__ import run as generate
from src.data_generator.config import GeneratorConfig
from src.data_generator.entities import generate_tables
from src.etl.classify import classify
from src.etl.extract import parse_sql_inserts
from src.etl.normalize import (
    CANONICAL_CATEGORIES,
    norm_category,
    norm_enum,
    norm_id,
    parse_dates,
    parse_money,
)
from src.etl.pipeline import run as etl_run
from src.etl.schemas import ALLOWED

AS_OF = pd.Timestamp("2026-12-12")
SCALE = 0.02
SEED = 20261213


# ----------------------------------------------------------------------------- unit
def test_parse_dates_formats():
    s = pd.Series(["1738107276", "1735691938000", "2026-03-01T10:00:00Z", "2026-03-01 10:00:00", "Mar 01, 2026",
                   "09 Aug 2026", "Sun, 09 Aug 2026 16:44:25 +0000", dt.datetime(2026, 1, 2), None, "N/A"])
    d, bad = parse_dates(s, dayfirst=True)
    assert d[0] == pd.Timestamp("2025-01-28 23:34:36")
    assert d[1] == pd.Timestamp("2025-01-01 00:38:58")
    assert d[2] == d[3] == pd.Timestamp("2026-03-01 10:00:00")
    assert d[4] == pd.Timestamp("2026-03-01") and d[5] == pd.Timestamp("2026-08-09")
    assert d[6] == pd.Timestamp("2026-08-09 16:44:25") and d[7] == pd.Timestamp("2026-01-02")
    assert d[8:].isna().all() and not bad.any()


def test_parse_dates_dayfirst_and_invalid():
    s = pd.Series(["05/03/2026", "13/03/2026", "03/13/2026", "2026-02-30", "00/00/0000", "TBD", "31/13/2025"])
    d1, bad1 = parse_dates(s, dayfirst=True)
    d2, _ = parse_dates(s, dayfirst=False)
    assert d1[0] == pd.Timestamp("2026-03-05") and d2[0] == pd.Timestamp("2026-05-03")  # ambiguous: source convention decides
    assert d1[1] == d2[1] == pd.Timestamp("2026-03-13")  # unambiguous either way
    assert d1[2] == pd.Timestamp("2026-03-13")
    assert bad1[3:].all() and d1[3:].isna().all()


def test_parse_money():
    v, bad = parse_money(pd.Series(["$1,234.50", "USD 12.50", "12,50", "7", None, "abc"]))
    assert v[:4].tolist() == [1234.5, 12.5, 12.5, 7.0]
    assert bad.tolist() == [False, False, False, False, False, True]


def test_categories_ids_enums():
    cats, unmapped = norm_category(pd.Series(["FASHION", "Beauty and Personal Care", "HEALTH_SUPPLEMENTS", "F&B", "Mom & Baby", "?"]))
    assert cats[:5].tolist() == ["Fashion", "Beauty & Personal Care", "Health & Supplements", "Food & Beverage", "Mother & Baby"]
    assert unmapped.tolist() == [False] * 5 + [True]
    assert norm_id(pd.Series([" s-00025 ", "S-00025"])).tolist() == ["S00025", "S00025"]
    # regression: "none" is a real enum value, not a null
    assert norm_enum(pd.Series(["none", "MISLEADING DESCRIPTION", "—"])).tolist() == ["none", "misleading_description", None]


def test_sql_is_parsed_not_executed():
    text = ("INSERT INTO t (a, b, c) VALUES ('O''Brien', NULL, 12.5);\n"
            "DROP TABLE x; -- ignored, never executed\n"
            "INSERT INTO t (a, b, c) VALUES ('x', 'y', 'z'); DELETE FROM t;\n")
    out = parse_sql_inserts(text)
    assert out["t"][0][2] == ["O'Brien", None, 12.5]
    assert len(out["t"]) == 1  # a line carrying a second statement is not accepted as an insert


def test_xml_entity_expansion_blocked(tmp_path):
    from src.etl.extract import enforcement_xml

    p = tmp_path / "enforcement_history.xml"
    p.write_text('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>'
                 '<enforcementHistory><action id="ENF000001" type="warning"><seller>&b;</seller></action></enforcementHistory>')
    with pytest.raises(EntitiesForbidden):
        enforcement_xml(p)


# ----------------------------------------------------------------------------- end to end
@pytest.fixture(scope="module")
def etl_env(tmp_path_factory):
    root = tmp_path_factory.mktemp("etl")
    raw, data = root / "raw", root / "data"
    generate(raw, seed=SEED, scale=SCALE, force=False, manifest=root / "manifest.json")
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in raw.iterdir()}
    summary = etl_run(raw, data, AS_OF, force=True)
    truth = generate_tables(GeneratorConfig(seed=SEED, scale=SCALE))
    return raw, data, summary, truth, before


def _good(data: Path, ent: str) -> pd.DataFrame:
    return pd.read_parquet(data / "good-data" / f"{ent}.parquet")


def test_raw_files_untouched(etl_env):
    raw, _, _, _, before = etl_env
    assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in raw.iterdir()} == before


def test_every_file_logged_and_classified(etl_env):
    raw, data, summary, _, _ = etl_env
    log = pd.read_csv(data / "etl_logs" / "etl_execution_log.csv")
    log = log[log["etl_batch_id"] == summary["etl_batch_id"]]
    assert sorted(log["file"]) == sorted(p.name for p in raw.iterdir())
    assert set(log["status"]) <= {"loaded", "quarantined", "archived", "skipped_empty"}
    assert sum(1 for _ in (data / "classified").rglob("*") if _.is_file()) == len(log)
    q = set(pd.read_csv(data / "quarantine" / "quarantine_log.csv")["file"])
    assert q == {"investigation_export_corrupted.xlsx", "legacy_case_archive.dat", "restricted_audit_report.pdf",
                 "scanned_moderation_notice.pdf"}
    mm = log[log["format_mismatch"]].set_index("file")["detected_format"].to_dict()
    assert mm == {"seller_notes.txt": "csv", "seller_watchlist_vendor.xls": "html"}


@pytest.mark.parametrize("ent,key", [("sellers", "seller_id"), ("products", "product_id"), ("transactions", "transaction_id"),
                                     ("violations", "violation_id"), ("investigations", "investigation_id"),
                                     ("enforcement", "enforcement_id"), ("appeals", "appeal_id"), ("operational_events", "event_id")])
def test_good_ids_are_true_unique_and_traced(etl_env, ent, key):
    _, data, _, truth, _ = etl_env
    g = _good(data, ent)
    assert g[key].is_unique
    assert set(g[key]) <= set(getattr(truth, ent)[key])  # nothing invented
    assert g[["source_file", "source_ref", "etl_batch_id"]].notna().all().all()
    assert not [c for c in g.columns if c.startswith("_")]


def test_master_entities_complete(etl_env):
    _, data, _, truth, _ = etl_env
    for ent, key in [("sellers", "seller_id"), ("products", "product_id")]:
        assert set(_good(data, ent)[key]) == set(getattr(truth, ent)[key])


def test_every_true_transaction_is_good_or_rejected(etl_env):
    _, data, _, truth, _ = etl_env
    good = set(_good(data, "transactions")["transaction_id"])
    rej = set(pd.read_parquet(data / "rejected" / "transactions.parquet")["transaction_id"].dropna())
    assert set(truth.transactions["transaction_id"]) <= good | rej
    assert len(good) >= 0.99 * len(truth.transactions)


def test_values_match_truth(etl_env):
    _, data, _, truth, _ = etl_env
    g = _good(data, "transactions").set_index("transaction_id")
    t = truth.transactions.set_index("transaction_id").loc[g.index]
    assert (g["order_value"] - t["order_value"]).abs().max() < 0.006
    assert (g["seller_id"] == t["seller_id"]).all() and (g["product_id"] == t["product_id"]).all()
    assert ((g["transaction_date"] - t["transaction_date"]).abs() < pd.Timedelta(minutes=1)).all()
    p = _good(data, "products").set_index("product_id")
    assert (p["product_category"] == truth.products.set_index("product_id").loc[p.index, "product_category"]).all()


def test_enums_and_categories_canonical(etl_env):
    _, data, _, _, _ = etl_env
    assert set(_good(data, "products")["product_category"]) <= set(CANONICAL_CATEGORIES)
    assert set(_good(data, "sellers")["seller_category"]) <= set(CANONICAL_CATEGORIES)
    assert set(_good(data, "violations")["violation_type"]) <= ALLOWED["violation_type"]
    assert set(_good(data, "transactions")["refund_status"]) <= ALLOWED["refund_status"]
    assert set(_good(data, "operational_events")["error_type"]) <= ALLOWED["error_type"]


def test_referential_integrity(etl_env):
    _, data, _, _, _ = etl_env
    s, p = _good(data, "sellers"), _good(data, "products")
    t, v = _good(data, "transactions"), _good(data, "violations")
    i, e, a = _good(data, "investigations"), _good(data, "enforcement"), _good(data, "appeals")
    assert p["seller_id"].isin(s["seller_id"]).all()
    assert t["product_id"].isin(p["product_id"]).all()
    assert v["seller_id"].isin(s["seller_id"]).all() and v["product_id"].dropna().isin(p["product_id"]).all()
    assert i["violation_id"].isin(v["violation_id"]).all()
    assert e["violation_id"].dropna().isin(v["violation_id"]).all()
    assert a["enforcement_id"].isin(e["enforcement_id"]).all()


def test_conflicting_cases_rejected_not_loaded(etl_env):
    _, data, _, truth, _ = etl_env
    i = _good(data, "investigations")
    assert not i["investigation_id"].str.startswith("INV9").any()
    r = pd.read_parquet(data / "rejected" / "investigations.parquet")
    assert r["reject_reason"].str.startswith("conflicting_duplicate_record").any()


def test_holdout_separated_from_features(etl_env):
    _, data, _, _, _ = etl_env
    assert (data / "ml_holdout" / "ml_holdout_seller_labels.parquet").exists()
    assert not list((data / "good-data").glob("ml_holdout*"))
    for f in (data / "good-data").glob("*.parquet"):
        cols = set(pd.read_parquet(f).columns)
        assert not cols & {"true_archetype", "is_high_risk_truth", "is_true_violation"}, f.name


def test_documents_extracted(etl_env):
    _, data, _, _, _ = etl_env
    d = pd.read_parquet(data / "good-data" / "documents.parquet")
    c = pd.read_parquet(data / "good-data" / "document_chunks.parquet")
    assert d["is_marked_fictional"].all()
    assert {"policy", "sop", "investigation_report", "incident_report", "rca", "email_appeal"} <= set(d["doc_type"])
    assert c["doc_id"].isin(d["doc_id"]).all() and (c["char_count"] <= 1200).all()
    pol = d[d["source_file"] == "policy_update_2026.txt"].iloc[0]
    assert "POL-2026-10" in pol["policy_codes"]


def test_dq_report_written(etl_env):
    _, data, summary, _, _ = etl_env
    md = (data / "data_quality_reports" / "dq_report_latest.md").read_text(encoding="utf-8")
    assert summary["etl_batch_id"] in md and "| transactions |" in md


def test_rerun_without_changes_is_skipped(etl_env):
    raw, data, _, _, _ = etl_env
    assert etl_run(raw, data, AS_OF, force=False)["status"] == "unchanged"


def test_classify_corrupt_and_mismatch(tmp_path):
    (tmp_path / "a.xlsx").write_bytes(b"PK\x03\x04garbage")
    (tmp_path / "b.txt").write_text("id,name\n1,x\n2,y\n", encoding="utf-8")
    (tmp_path / "c.csv").write_text("", encoding="utf-8")
    assert classify(tmp_path / "a.xlsx").condition == "corrupted"
    b = classify(tmp_path / "b.txt")
    assert b.detected_format == "csv" and b.mismatch
    assert classify(tmp_path / "c.csv").condition == "empty"

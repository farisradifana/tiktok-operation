"""Phase 5 tests: rule score config and boundaries, leakage controls, splits, metrics, model versioning, migration 0002.
Live checks (SQL features vs Python features, row counts) run with: .\\scripts\\risk.cmd publish
"""
from __future__ import annotations

import ast
import copy
import json
import re

import numpy as np
import pandas as pd
import pytest

from src.db.conn import ROOT
from src.db.migrate import files
from src.risk import features, models, registry, rules
from src.risk.pipeline import load_config, review_priority

CFG = load_config()
RC = CFG["rule_score"]
SQL2 = next(p for p in files() if p.name.startswith("0002")).read_text(encoding="utf-8")


def _feat(**over) -> pd.DataFrame:
    base = {"violations_365d": 0, "severity_points_365d": 0, "refund_rate": 0, "chargeback_rate": 0, "burst_ratio": 1,
            "txn_count": 50, "repeat_confirmed_same_type": 0, "confirmed_investigations": 0}
    base.update(over)
    return pd.DataFrame([base], index=pd.Index(["S1"], name="seller_id")).astype(float)


# ----------------------------------------------------------------------------- rule score
def test_config_weights_match_brief_and_sum_to_one():
    assert RC["weights"] == {"violation_frequency": 0.30, "violation_severity": 0.25, "transaction_anomaly": 0.20,
                             "repeat_violation": 0.15, "investigation_history": 0.10}
    assert RC["categories"] == {"low": 0, "medium": 30, "high": 50, "critical": 80}


@pytest.mark.parametrize("mutate", [
    lambda c: c["weights"].update(violation_frequency=0.5),            # sum != 1
    lambda c: c["weights"].pop("repeat_violation"),                    # missing component
    lambda c: c["categories"].update(high=20),                         # not increasing
])
def test_invalid_config_is_rejected(mutate):
    bad = copy.deepcopy(RC)
    mutate(bad)
    with pytest.raises(ValueError):
        rules.validate_config(bad)


@pytest.mark.parametrize("score,cat", [(0, "low"), (29.99, "low"), (30, "medium"), (49.99, "medium"),
                                       (50, "high"), (79.99, "high"), (80, "critical"), (100, "critical")])
def test_category_boundaries(score, cat):
    assert rules.category(pd.Series([score]), RC["categories"]).iloc[0] == cat


def test_score_range_and_weights():
    assert rules.score(_feat(), RC)["rule_score"].iloc[0] == 0
    worst = _feat(violations_365d=99, severity_points_365d=999, refund_rate=1, txn_count=99,
                  repeat_confirmed_same_type=99, confirmed_investigations=99)
    assert rules.score(worst, RC)["rule_score"].iloc[0] == 100
    # only frequency at its cap -> exactly the frequency weight
    only_freq = rules.score(_feat(violations_365d=RC["caps"]["violations_365d"]), RC)
    assert only_freq["rule_score"].iloc[0] == pytest.approx(100 * RC["weights"]["violation_frequency"])
    assert only_freq["top_driver"].iloc[0] == "violation_frequency"


def test_weights_are_configurable():
    rc = copy.deepcopy(RC)
    rc["weights"] = {"violation_frequency": 1.0, "violation_severity": 0.0, "transaction_anomaly": 0.0,
                     "repeat_violation": 0.0, "investigation_history": 0.0}
    assert rules.score(_feat(violations_365d=RC["caps"]["violations_365d"]), rc)["rule_score"].iloc[0] == 100


def test_transaction_anomaly_needs_enough_transactions():
    few = _feat(refund_rate=1.0, txn_count=RC["transaction_anomaly"]["min_transactions"] - 1)
    assert rules.components(few, RC)["transaction_anomaly"].iloc[0] == 0
    many = _feat(refund_rate=1.0, txn_count=RC["transaction_anomaly"]["min_transactions"])
    assert rules.components(many, RC)["transaction_anomaly"].iloc[0] == 1


def test_review_priority():
    df = pd.DataFrame({"rule_category": ["critical", "high", "low", "low", "medium", "low"],
                       "ml_flag": [False, False, True, True, False, False],
                       "is_anomaly": [False, False, True, False, False, False]})
    assert list(review_priority(df)) == ["P1", "P2", "P2", "P3", "P3", "P4"]


# ----------------------------------------------------------------------------- leakage controls
@pytest.fixture(scope="module")
def seller_features() -> pd.DataFrame:
    return features.build(ROOT / "data", pd.Timestamp("2026-12-12"), CFG)


def test_features_exclude_label_proxies(seller_features):
    cols = " ".join(seller_features.columns)
    for proxy in ("status", "watchlist", "note", "archetype", "high_risk_truth", "rule_score"):
        assert proxy not in cols
    assert seller_features.index.is_unique and len(seller_features) == 10_000
    assert np.isfinite(seller_features.to_numpy()).all()


def test_features_do_not_read_proxy_tables():
    tree = ast.parse((ROOT / "src/risk/features.py").read_text(encoding="utf-8"))
    doc = tree.body[0].value if isinstance(tree.body[0], ast.Expr) else None
    literals = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and n is not doc}
    assert not literals & {"seller_watchlist", "seller_notes", "seller_status", "ml_holdout", "true_archetype"}
    assert "sellers" in literals  # sanity: the walk sees real table names


def test_label_is_held_out_truth_not_rule_score():
    assert CFG["supervised"]["label"] == "is_high_risk_truth"


def test_split_is_disjoint_stratified_and_deterministic():
    rng = np.random.default_rng(0)
    arch = rng.choice(["normal", "risky", "fraud_ring", "repeat_offender"], 2000, p=[0.82, 0.12, 0.03, 0.03])
    labels = pd.DataFrame({"true_archetype": arch}, index=[f"S{i:05d}" for i in range(2000)])
    s1, s2 = models.split(labels, CFG["supervised"]), models.split(labels, CFG["supervised"])
    assert s1.equals(s2)
    assert s1.value_counts().to_dict() == {"train": 1200, "validation": 400, "test": 400}
    for a in ("fraud_ring", "repeat_offender"):
        share = (s1[labels["true_archetype"] == a] == "test").mean()
        assert 0.1 < share < 0.3


# ----------------------------------------------------------------------------- metrics
def test_metrics_confusion_and_fpr():
    y = np.array([1, 1, 0, 0, 0, 0])
    p = np.array([0.9, 0.2, 0.8, 0.1, 0.1, 0.1])
    m = models.metrics(y, p, 0.5)
    assert m["confusion_matrix"] == {"tn": 3, "fp": 1, "fn": 1, "tp": 1}
    assert m["precision"] == 0.5 and m["recall"] == 0.5 and m["false_positive_rate"] == 0.25


# ----------------------------------------------------------------------------- model versioning
def test_version_id_is_deterministic_and_sensitive():
    a = registry.version_id("rf", "etl_x", {"d": 1}, ["f1"])
    assert a == registry.version_id("rf", "etl_x", {"d": 1}, ["f1"])
    assert a != registry.version_id("rf", "etl_x", {"d": 2}, ["f1"])
    assert a != registry.version_id("rf", "etl_y", {"d": 1}, ["f1"])


def test_tampered_model_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "MODELS", tmp_path)
    meta = registry.save("demo", {"w": 1}, "etl_t", {"p": 1}, ["f"], {})
    obj, _ = registry.load_model("demo", meta["model_version"])
    assert obj == {"w": 1}
    (tmp_path / "demo" / meta["model_version"] / "model.joblib").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="sha256"):
        registry.load_model("demo", meta["model_version"])
    with pytest.raises(ValueError, match="outside"):
        registry.load_model("..", "..")


def test_evaluation_artifact_reports_required_metrics():
    ev = json.loads((ROOT / "data/risk/evaluation.json").read_text(encoding="utf-8"))
    m = ev["random_forest"]["test"]
    for k in ("precision", "recall", "f1", "roc_auc", "false_positive_rate", "confusion_matrix"):
        assert k in m
    assert ev["random_forest"]["importance_top15"]
    assert ev["split"]["test"]["n"] > 0


# ----------------------------------------------------------------------------- migration 0002
def test_migration_0002_scope_and_access():
    targets = set(re.findall(r"(?:table|view|index on)\s+([a-z_]+)\.", SQL2))
    assert targets == {"governance"}
    assert not re.search(r"\b(drop|truncate|delete|alter role)\b", SQL2, re.I)
    for t in ("analytics_settings", "model_registry", "risk_scores", "ml_predictions"):
        assert f"create table governance.{t}" in SQL2 and f"'{t}'" in SQL2  # in the RLS loop
    assert "enable row level security" in SQL2
    assert SQL2.count("security_invoker = true") == 2
    assert "to anon" not in SQL2 and "to authenticated" not in SQL2


def test_sql_feature_view_has_consistency_columns():
    mv = SQL2.split("create materialized view governance.mv_seller_features", 1)[1].split("with no data", 1)[0]
    for col in features.SQL_CONSISTENT:
        assert f"as {col}" in mv

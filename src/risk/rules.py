"""Rule-based seller risk score (0..100) from five configurable components. Experimental prototype assumptions."""
from __future__ import annotations

import numpy as np
import pandas as pd

COMPONENTS = ["violation_frequency", "violation_severity", "transaction_anomaly", "repeat_violation", "investigation_history"]


def validate_config(rc: dict) -> None:
    w = rc["weights"]
    if set(w) != set(COMPONENTS):
        raise ValueError(f"rule_score.weights must have exactly: {COMPONENTS}")
    if abs(sum(w.values()) - 1.0) > 1e-9 or min(w.values()) < 0:
        raise ValueError("rule_score.weights must be >= 0 and sum to 1.0")
    cats = rc["categories"]
    if list(cats) != ["low", "medium", "high", "critical"] or sorted(cats.values()) != list(cats.values()) or cats["low"] != 0:
        raise ValueError("rule_score.categories must be low=0 < medium < high < critical, in that order")


def _scaled(x: pd.Series, normal: float, cap: float) -> pd.Series:
    return ((x - normal) / (cap - normal)).clip(0, 1)


def components(feat: pd.DataFrame, rc: dict) -> pd.DataFrame:
    caps, ta = rc["caps"], rc["transaction_anomaly"]
    c = pd.DataFrame(index=feat.index)
    c["violation_frequency"] = (feat["violations_365d"] / caps["violations_365d"]).clip(0, 1)
    c["violation_severity"] = (feat["severity_points_365d"] / caps["severity_points_365d"]).clip(0, 1)
    anomaly = pd.concat([_scaled(feat[k], ta[k]["normal"], ta[k]["cap"]) for k in ("refund_rate", "chargeback_rate", "burst_ratio")],
                        axis=1).max(axis=1)
    c["transaction_anomaly"] = anomaly.where(feat["txn_count"] >= ta["min_transactions"], 0.0)
    c["repeat_violation"] = (feat["repeat_confirmed_same_type"] / caps["repeat_confirmed_same_type"]).clip(0, 1)
    c["investigation_history"] = (feat["confirmed_investigations"] / caps["confirmed_investigations"]).clip(0, 1)
    return c


def category(score: pd.Series, cats: dict) -> pd.Series:
    bounds = list(cats.values())
    labels = list(cats)
    idx = np.searchsorted(bounds, score.to_numpy(), side="right") - 1
    return pd.Series(np.array(labels)[idx], index=score.index)


def score(feat: pd.DataFrame, rc: dict) -> pd.DataFrame:
    validate_config(rc)
    c = components(feat, rc)
    out = c.add_prefix("comp_")
    out["rule_score"] = (100 * sum(c[k] * rc["weights"][k] for k in COMPONENTS)).round(2)
    out["rule_category"] = category(out["rule_score"], rc["categories"])
    out["top_driver"] = pd.DataFrame({k: c[k] * rc["weights"][k] for k in COMPONENTS}).idxmax(axis=1).where(out["rule_score"] > 0)
    return out

"""Seller-level features from the validated ETL output (data/good-data). One row per seller.

Only observed operational data is used. Label proxies are excluded on purpose (see config features.excluded):
in the simulation, seller_status 'under_review' and watchlist membership are derived from the hidden archetype.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}

# Features computed identically in SQL (governance.mv_seller_features), used for the consistency check.
SQL_CONSISTENT = ["txn_count", "gmv", "refund_rate", "chargeback_rate", "violations_total", "violations_365d",
                  "confirmed_365d", "severity_points_365d", "enforcement_count", "confirmed_investigations", "product_count"]


def _read(data_dir: Path, name: str) -> pd.DataFrame:
    return pd.read_parquet(data_dir / "good-data" / f"{name}.parquet")


def build(data_dir: Path, as_of: pd.Timestamp, cfg: dict) -> pd.DataFrame:
    end = as_of.normalize() + pd.Timedelta(days=1)  # exclusive upper bound: the whole as-of day counts
    w_start = end - pd.Timedelta(days=cfg["features"]["window_days"])
    r_start = end - pd.Timedelta(days=cfg["features"]["recent_days"])
    sev_pts = cfg["rule_score"]["severity_points"]

    s = _read(data_dir, "sellers").set_index("seller_id")
    f = pd.DataFrame(index=s.index)
    f["account_age_days"] = s["account_age_days"].astype(float)
    f["verification_unverified"] = s["verification_status"].isin(["unverified", "rejected"]).astype(int)
    f["verification_pending"] = (s["verification_status"] == "pending").astype(int)

    p = _read(data_dir, "products")
    g = p.groupby("seller_id")
    f["product_count"] = g.size()
    f["high_risk_product_share"] = g["policy_risk_category"].apply(lambda x: x.isin(["high", "restricted"]).mean())
    f["removed_listing_share"] = g["listing_status"].apply(lambda x: (x == "removed").mean())
    f["avg_product_price"] = g["product_price"].mean()

    t = _read(data_dir, "transactions")
    t = t[t["transaction_date"] < end]
    g = t.groupby("seller_id")
    f["txn_count"] = g.size()
    f["txn_count_90d"] = t[t["transaction_date"] >= r_start].groupby("seller_id").size()
    f["gmv"] = g["order_value"].sum()
    f["avg_order_value"] = g["order_value"].mean()
    f["refund_rate"] = g["refund_status"].apply(lambda x: (x == "refunded").mean())
    f["chargeback_rate"] = g["payment_status"].apply(lambda x: (x == "chargeback").mean())
    f["failed_payment_rate"] = g["payment_status"].apply(lambda x: (x == "failed").mean())
    f["avg_rating"] = g["customer_rating"].mean()
    f["avg_txn_frequency"] = g["transaction_frequency"].mean()
    daily = t.groupby(["seller_id", t["transaction_date"].dt.normalize()]).size()
    dg = daily.groupby(level=0)
    f["active_days"] = dg.size()
    f["burst_ratio"] = dg.max() / dg.mean()

    v = _read(data_dir, "violations")
    v = v[v["violation_date"] < end].assign(sev=lambda d: d["violation_severity"].map(sev_pts),
                                             rank=lambda d: d["violation_severity"].map(SEVERITY_RANK))
    vw = v[v["violation_date"] >= w_start]
    f["violations_total"] = v.groupby("seller_id").size()
    f["violations_365d"] = vw.groupby("seller_id").size()
    f["violations_90d"] = v[v["violation_date"] >= r_start].groupby("seller_id").size()
    conf = vw[vw["violation_status"] == "confirmed"]
    f["confirmed_365d"] = conf.groupby("seller_id").size()
    f["dismissed_share"] = v.groupby("seller_id")["violation_status"].apply(lambda x: (x == "dismissed").mean())
    f["severity_points_365d"] = vw.groupby("seller_id")["sev"].sum()
    f["max_severity_rank"] = v.groupby("seller_id")["rank"].max()
    f["distinct_violation_types"] = v.groupby("seller_id")["violation_type"].nunique()
    f["repeat_confirmed_same_type"] = conf.groupby("seller_id").size() - conf.groupby("seller_id")["violation_type"].nunique()

    i = _read(data_dir, "investigations").merge(v[["violation_id", "seller_id"]], on="violation_id")
    i = i[i["investigation_start"] < end]
    g = i.groupby("seller_id")
    f["investigation_count"] = g.size()
    f["confirmed_investigations"] = g["investigation_result"].apply(lambda x: (x == "violation_confirmed").sum())
    f["open_investigations"] = g["investigation_status"].apply(lambda x: x.isin(["open", "in_progress", "escalated"]).sum())

    e = _read(data_dir, "enforcement")
    e = e[e["enforcement_date"] < end]
    g = e.groupby("seller_id")
    f["enforcement_count"] = g.size()
    f["severe_enforcement_count"] = g["enforcement_type"].apply(
        lambda x: x.isin(["fund_hold", "temporary_suspension", "permanent_ban"]).sum())
    f["reversed_enforcement_count"] = g["enforcement_status"].apply(lambda x: (x == "reversed").sum())

    a = _read(data_dir, "appeals")
    a = a[a["appeal_date"] < end]
    g = a.groupby("seller_id")
    f["appeal_count"] = g.size()
    f["appeal_overturned_count"] = g["reviewer_decision"].apply(lambda x: (x == "overturned").sum())

    # Missing = no activity. Counts and rates become 0; indicators keep "no data" distinguishable.
    f["no_transactions"] = f["txn_count"].isna().astype(int)
    f["rating_missing"] = f["avg_rating"].isna().astype(int)
    f = f.fillna(0.0)
    f["violations_per_100_txn"] = np.where(f["txn_count"] > 0, 100 * f["violations_total"] / f["txn_count"].clip(lower=1), 0.0)
    f.index.name = "seller_id"
    return f.astype(float).sort_index()

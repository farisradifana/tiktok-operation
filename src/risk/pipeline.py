"""Phase 5 pipeline: features -> rule score -> Isolation Forest -> Random Forest -> evaluation -> artifacts + model card."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import yaml

from src.db.conn import ROOT

from . import features, models, registry, rules
from .model_card import write_model_card

CONFIG = ROOT / "config" / "risk_config.yaml"


def load_config(path: Path = CONFIG) -> dict:
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    rules.validate_config(cfg["rule_score"])
    return cfg


def review_priority(df: pd.DataFrame) -> pd.Series:
    """P1..P4 for the investigation queue. Rules first (explainable); ML and anomaly signals raise priority."""
    p = pd.Series("P4", index=df.index)
    p[(df["rule_category"] == "medium") | df["ml_flag"] | df["is_anomaly"]] = "P3"
    p[(df["rule_category"] == "high") | (df["ml_flag"] & df["is_anomaly"])] = "P2"
    p[df["rule_category"] == "critical"] = "P1"
    return p


def run(data_dir: Path | None = None, out_dir: Path | None = None, docs_dir: Path | None = None,
        cfg: dict | None = None) -> dict:
    t0 = time.time()
    data_dir, out_dir = data_dir or ROOT / "data", out_dir or ROOT / "data" / "risk"
    cfg = cfg or load_config()
    out_dir.mkdir(parents=True, exist_ok=True)
    reg = json.loads((data_dir / "etl_registry.json").read_text(encoding="utf-8"))
    batch, as_of = reg["etl_batch_id"], pd.Timestamp(reg["as_of"])

    feat = features.build(data_dir, as_of, cfg)
    labels = pd.read_parquet(data_dir / "ml_holdout" / "ml_holdout_seller_labels.parquet").set_index("seller_id")
    labels = labels.loc[feat.index]  # every seller has a label; fails loudly if not
    y = labels[cfg["supervised"]["label"]].astype(int)
    sp = models.split(labels, cfg["supervised"])

    # rule-based score (no training; evaluated on the same test split for comparison)
    rs = rules.score(feat, cfg["rule_score"])

    # anomaly detection
    if_model, if_score = models.fit_isolation_forest(feat, sp, cfg["anomaly"])
    an = if_score(feat)

    # supervised model
    rf = models.fit_random_forest(feat, y, sp, cfg["supervised"])
    prob = pd.Series(rf["model"].predict_proba(feat)[:, 1], index=feat.index)

    te, va = sp == "test", sp == "validation"
    ev = {
        "as_of": str(as_of.date()), "etl_batch_id": batch, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "label": {"name": cfg["supervised"]["label"], "definition": "hidden generator archetype is not 'normal' "
                  "(risky, fraud_ring or repeat_offender); held out from all features", "positive_rate": round(float(y.mean()), 4)},
        "split": {k: {"n": int((sp == k).sum()), "positives": int(y[sp == k].sum())} for k in ("train", "validation", "test")},
        "features": list(feat.columns), "excluded_features": cfg["features"]["excluded"],
        "rule_score": {
            "test_at_high": models.metrics(y[te].to_numpy(), (rs["rule_score"][te] / 100).to_numpy(), cfg["rule_score"]["categories"]["high"] / 100),
            "test_at_medium": models.metrics(y[te].to_numpy(), (rs["rule_score"][te] / 100).to_numpy(), cfg["rule_score"]["categories"]["medium"] / 100),
            "category_by_archetype": pd.crosstab(rs["rule_category"], labels["true_archetype"]).to_dict(),
        },
        "isolation_forest": {"test": models.metrics(y[te].to_numpy(), an["anomaly_score"][te].to_numpy(), 1 - cfg["anomaly"]["contamination"]),
                             "flagged_share_all": round(float(an["is_anomaly"].mean()), 4)},
        "random_forest": {"params": rf["params"], "grid": rf["grid"], "threshold": round(rf["threshold"], 4),
                          "validation": models.metrics(y[va].to_numpy(), prob[va].to_numpy(), rf["threshold"]),
                          "test": models.metrics(y[te].to_numpy(), prob[te].to_numpy(), rf["threshold"]),
                          "train_roc_auc": round(float(models.roc_auc_score(y[sp == "train"], prob[sp == "train"])), 4)},
    }
    imp = models.importance(rf["model"], feat[te], y[te], cfg["supervised"]["random_state"])
    ev["random_forest"]["importance_top15"] = imp.head(15).to_dict("records")
    ev["random_forest"]["test_recall_by_archetype"] = {
        a: round(float((prob[te & (labels["true_archetype"] == a)] >= rf["threshold"]).mean()), 4)
        for a in sorted(labels["true_archetype"].unique())}

    if_meta = registry.save("isolation_forest_seller", if_model, batch,
                            {k: cfg["anomaly"][k] for k in ("n_estimators", "contamination", "random_state")},
                            list(feat.columns), ev["isolation_forest"])
    rf_meta = registry.save("random_forest_seller_risk", rf["model"], batch, rf["params"], list(feat.columns),
                            {"validation": ev["random_forest"]["validation"], "test": ev["random_forest"]["test"]},
                            {"decision_threshold": rf["threshold"], "label": cfg["supervised"]["label"]})
    ev["isolation_forest"]["model_version"] = if_meta["model_version"]
    ev["random_forest"]["model_version"] = rf_meta["model_version"]

    scores = rs.join(an)
    scores["ml_probability"] = prob.round(4)
    scores["ml_flag"] = prob >= rf["threshold"]
    scores["review_priority"] = review_priority(scores)
    scores["split"] = sp
    scores["if_model_version"] = if_meta["model_version"]
    scores["rf_model_version"] = rf_meta["model_version"]
    scores["as_of"] = as_of
    scores["etl_batch_id"] = batch
    ev["review_priority_counts"] = scores["review_priority"].value_counts().sort_index().to_dict()

    feat.reset_index().to_parquet(out_dir / "seller_features.parquet", index=False)
    scores.reset_index().to_parquet(out_dir / "seller_risk_scores.parquet", index=False)
    imp.to_csv(out_dir / "rf_feature_importance.csv", index=False)
    ev["seconds"] = round(time.time() - t0, 1)
    (out_dir / "evaluation.json").write_text(json.dumps(ev, indent=2, default=str), encoding="utf-8")
    write_model_card(ev, cfg, (docs_dir or ROOT / "docs") / "MODEL_CARD.md")
    return ev

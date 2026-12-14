"""Write risk scores, predictions and model registry to Postgres, then check SQL features against Python features.

One transaction: if the SQL feature view does not match the local features, everything is rolled back.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from src.db.conn import ROOT
from src.db.load import _db_columns, copy_frame, prepare

from .features import SQL_CONSISTENT
from .registry import MODELS

TOLERANCE = 1e-6


def _registry_rows(versions: list[str]) -> list[dict]:
    rows = []
    for v in versions:
        name = v.rsplit("-", 2)[0]
        meta = json.loads((MODELS / name / v / "metadata.json").read_text(encoding="utf-8"))
        rows.append(meta)
    return rows


def publish(conn, data_dir: Path | None = None) -> dict:
    data_dir = data_dir or ROOT / "data"
    risk = data_dir / "risk"
    scores = pd.read_parquet(risk / "seller_risk_scores.parquet")
    feats = pd.read_parquet(risk / "seller_features.parquet").set_index("seller_id")
    batch, as_of = scores["etl_batch_id"].iloc[0], pd.Timestamp(scores["as_of"].iloc[0]).date()
    versions = [scores["if_model_version"].iloc[0], scores["rf_model_version"].iloc[0]]
    metas = _registry_rows(versions)

    with conn.cursor() as cur:
        try:
            cur.execute("insert into governance.analytics_settings (id, as_of, etl_batch_id) values (true, %s, %s) "
                        "on conflict (id) do update set as_of = excluded.as_of, etl_batch_id = excluded.etl_batch_id, updated_at = now()",
                        (as_of, batch))
            for m in metas:
                cur.execute("update governance.model_registry set is_active = false where model_name = %s and model_version <> %s",
                            (m["model_name"], m["model_version"]))
                cur.execute("""insert into governance.model_registry (model_version, model_name, algorithm, params, features, metrics,
                               decision_threshold, training_batch, sklearn_version, artifact_sha256, created_at, is_active)
                               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true)
                               on conflict (model_version) do update set is_active = true""",
                            (m["model_version"], m["model_name"], m["algorithm"], json.dumps(m["params"]), json.dumps(m["features"]),
                             json.dumps(m["metrics"]), m.get("decision_threshold"), m["training_batch"], m["sklearn_version"],
                             m["artifact_sha256"], m["created_at"]))
            # scores are a full snapshot per run; predictions are kept per model version
            cur.execute("delete from governance.risk_scores")
            cols = _db_columns(cur, "governance", "risk_scores")
            rs = scores[[c for c in scores.columns if c in cols]]
            copy_frame(cur, "governance", "risk_scores", prepare(rs, cols, "governance.risk_scores"))
            pred = pd.concat([
                pd.DataFrame({"model_version": versions[0], "seller_id": scores["seller_id"], "model_name": metas[0]["model_name"],
                              "score": scores["anomaly_score"], "flag": scores["is_anomaly"], "split": scores["split"]}),
                pd.DataFrame({"model_version": versions[1], "seller_id": scores["seller_id"], "model_name": metas[1]["model_name"],
                              "score": scores["ml_probability"], "flag": scores["ml_flag"], "split": scores["split"]})])
            cur.execute("delete from governance.ml_predictions where model_version = any(%s)", (versions,))
            pcols = _db_columns(cur, "governance", "ml_predictions")
            copy_frame(cur, "governance", "ml_predictions", prepare(pred, pcols, "governance.ml_predictions"))
            cur.execute("refresh materialized view governance.mv_seller_features")

            # consistency: SQL features vs Python features
            cur.execute("select seller_id, " + ", ".join(SQL_CONSISTENT) + " from governance.mv_seller_features")
            sqlf = pd.DataFrame(cur.fetchall(), columns=["seller_id", *SQL_CONSISTENT]).set_index("seller_id").astype(float)
            local = feats.loc[sqlf.index, SQL_CONSISTENT]
            diff = {c: float(np.abs(sqlf[c] - local[c]).max()) for c in SQL_CONSISTENT}
            bad = {c: d for c, d in diff.items() if d > TOLERANCE * max(1.0, float(local[c].abs().max()))}
            if len(sqlf) != len(feats) or bad:
                raise RuntimeError(f"SQL features differ from Python features: rows {len(sqlf)}/{len(feats)}, {bad}")
            conn.commit()
        except BaseException:  # prepare() raises SystemExit on a schema mismatch; roll back in every case
            conn.rollback()
            raise
    return {"etl_batch_id": batch, "as_of": str(as_of), "risk_scores": len(scores), "ml_predictions": len(pred),
            "models": versions, "feature_max_abs_diff": diff}

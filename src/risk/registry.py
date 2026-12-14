"""Model versioning: models/<name>/<version>/{model.joblib, metadata.json}.

Version = <name>-<etl batch>-<sha8 of params, features, data batch and library versions>, so the same inputs give the
same version and any change gives a new one. joblib files are pickles: load_model() only loads from this project's
models folder and checks the recorded sha256 first. Never load model files from elsewhere.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import joblib
import sklearn

from src.db.conn import ROOT

MODELS = ROOT / "models"


def version_id(name: str, batch: str, params: dict, features: list[str]) -> str:
    key = json.dumps({"params": params, "features": features, "batch": batch, "sklearn": sklearn.__version__}, sort_keys=True)
    return f"{name}-{batch.removeprefix('etl_')}-{hashlib.sha256(key.encode()).hexdigest()[:8]}"


def save(name: str, model, batch: str, params: dict, features: list[str], metrics: dict, extra: dict | None = None) -> dict:
    ver = version_id(name, batch, params, features)
    d = MODELS / name / ver
    d.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, d / "model.joblib", compress=3)
    meta = {"model_name": name, "model_version": ver, "algorithm": type(model).__name__, "params": params,
            "features": features, "training_batch": batch, "sklearn_version": sklearn.__version__,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "artifact_sha256": hashlib.sha256((d / "model.joblib").read_bytes()).hexdigest(),
            "metrics": metrics, **(extra or {})}
    (d / "metadata.json").write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    return meta


def load_model(name: str, version: str):
    d = (MODELS / name / version).resolve()
    if MODELS.resolve() not in d.parents:
        raise ValueError("model path outside the models folder")
    meta = json.loads((d / "metadata.json").read_text(encoding="utf-8"))
    if hashlib.sha256((d / "model.joblib").read_bytes()).hexdigest() != meta["artifact_sha256"]:
        raise ValueError(f"{version}: model file does not match its recorded sha256; refusing to load")
    return joblib.load(d / "model.joblib"), meta

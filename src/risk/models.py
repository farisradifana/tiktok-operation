"""Anomaly detection (Isolation Forest) and supervised risk classification (Random Forest), with honest evaluation.

Leakage controls:
- Labels are the generator's held-out archetypes (data/ml_holdout), never the rule score.
- Sellers are split once into train / validation / test (stratified by archetype). Model choice and the decision
  threshold use validation only; reported metrics come from the untouched test set.
- The Isolation Forest is fitted on the training split only; it never sees labels.
- Label-proxy fields (seller_status, watchlist, notes) are not features (see features.py).
"""
from __future__ import annotations

import itertools

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.inspection import permutation_importance
from sklearn.metrics import (
    average_precision_score,
    confusion_matrix,
    f1_score,
    precision_recall_curve,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import train_test_split


def split(labels: pd.DataFrame, cfg: dict) -> pd.Series:
    sp, seed = cfg["split"], cfg["random_state"]
    ids, strat = labels.index.to_numpy(), labels["true_archetype"].to_numpy()
    _train, rest, _, s_rest = train_test_split(ids, strat, train_size=sp["train"], stratify=strat, random_state=seed)
    val, test = train_test_split(rest, train_size=sp["validation"] / (sp["validation"] + sp["test"]), stratify=s_rest,
                                 random_state=seed)
    out = pd.Series("train", index=labels.index, name="split")
    out[val], out[test] = "validation", "test"
    return out


def metrics(y: np.ndarray, prob: np.ndarray, thr: float) -> dict:
    pred = (prob >= thr).astype(int)
    tn, fp, fn, tp = confusion_matrix(y, pred, labels=[0, 1]).ravel()
    return {"threshold": round(float(thr), 4), "n": int(len(y)), "positives": int(y.sum()),
            "precision": round(precision_score(y, pred, zero_division=0), 4),
            "recall": round(recall_score(y, pred, zero_division=0), 4),
            "f1": round(f1_score(y, pred, zero_division=0), 4),
            "roc_auc": round(roc_auc_score(y, prob), 4),
            "pr_auc": round(average_precision_score(y, prob), 4),
            "false_positive_rate": round(fp / (fp + tn), 4) if (fp + tn) else 0.0,
            "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)}}


def best_f1_threshold(y: np.ndarray, prob: np.ndarray) -> float:
    p, r, t = precision_recall_curve(y, prob)
    f1 = np.where(p + r > 0, 2 * p * r / (p + r), 0)[:-1]
    return float(t[int(np.argmax(f1))])


# ----------------------------------------------------------------------------- Isolation Forest
def fit_isolation_forest(X: pd.DataFrame, splits: pd.Series, cfg: dict):
    tr = X[splits == "train"]
    model = IsolationForest(n_estimators=cfg["n_estimators"], contamination=cfg["contamination"],
                            random_state=cfg["random_state"], n_jobs=-1).fit(tr)
    ref = np.sort(-model.score_samples(tr))  # higher = more anomalous

    def score(Z: pd.DataFrame) -> pd.DataFrame:
        raw = -model.score_samples(Z)
        pct = np.searchsorted(ref, raw, side="right") / len(ref)  # percentile vs the training population
        return pd.DataFrame({"anomaly_score": pct.round(4), "is_anomaly": model.predict(Z) == -1}, index=Z.index)

    return model, score


# ----------------------------------------------------------------------------- Random Forest
def fit_random_forest(X: pd.DataFrame, y: pd.Series, splits: pd.Series, cfg: dict) -> dict:
    tr, va = splits == "train", splits == "validation"
    grid = cfg["param_grid"]
    trials = []
    for depth, leaf in itertools.product(grid["max_depth"], grid["min_samples_leaf"]):
        m = RandomForestClassifier(n_estimators=cfg["n_estimators"], max_depth=depth, min_samples_leaf=leaf,
                                   class_weight=cfg["class_weight"], random_state=cfg["random_state"], n_jobs=-1)
        m.fit(X[tr], y[tr])
        pv = m.predict_proba(X[va])[:, 1]
        trials.append({"max_depth": depth, "min_samples_leaf": leaf, "val_pr_auc": round(average_precision_score(y[va], pv), 4),
                       "val_roc_auc": round(roc_auc_score(y[va], pv), 4), "model": m})
    best = max(trials, key=lambda t: (t["val_pr_auc"], t["val_roc_auc"]))
    model = best["model"]
    thr = best_f1_threshold(y[va].to_numpy(), model.predict_proba(X[va])[:, 1])
    return {"model": model, "threshold": thr,
            "params": {"n_estimators": cfg["n_estimators"], "max_depth": best["max_depth"],
                       "min_samples_leaf": best["min_samples_leaf"], "class_weight": cfg["class_weight"],
                       "random_state": cfg["random_state"]},
            "grid": [{k: v for k, v in t.items() if k != "model"} for t in trials]}


def importance(model, X: pd.DataFrame, y: pd.Series, seed: int) -> pd.DataFrame:
    perm = permutation_importance(model, X, y, scoring="average_precision", n_repeats=5, random_state=seed, n_jobs=-1)
    return (pd.DataFrame({"feature": X.columns, "permutation_pr_auc_drop": perm.importances_mean.round(4),
                          "permutation_std": perm.importances_std.round(4), "impurity": model.feature_importances_.round(4)})
            .sort_values("permutation_pr_auc_drop", ascending=False).reset_index(drop=True))

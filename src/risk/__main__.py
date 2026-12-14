"""CLI: python -m src.risk {train | publish | status}

train    features -> rule score -> Isolation Forest -> Random Forest -> evaluation; writes data/risk, models, docs/MODEL_CARD.md
publish  writes scores, predictions and model registry to Postgres (needs migration 0002) and checks SQL vs Python features
status   prints the last local evaluation (no database)
FICTIONAL simulation: synthetic data, experimental weights and thresholds (config/risk_config.yaml).
"""
from __future__ import annotations

import argparse
import json
import sys

from src.db.conn import ROOT


def _summary(ev: dict) -> None:
    print(f"batch {ev['etl_batch_id']} | as-of {ev['as_of']} | label {ev['label']['name']} "
          f"(positive rate {ev['label']['positive_rate']:.1%})")
    print("split:", ", ".join(f"{k} {v['n']} ({v['positives']} pos)" for k, v in ev["split"].items()))
    print(f"{'test metrics':26s} {'prec':>6s} {'recall':>6s} {'f1':>6s} {'rocauc':>6s} {'prauc':>6s} {'fpr':>6s}")
    rows = [("rule score >= high", ev["rule_score"]["test_at_high"]),
            ("rule score >= medium", ev["rule_score"]["test_at_medium"]),
            ("isolation forest top 5%", ev["isolation_forest"]["test"]),
            ("random forest", ev["random_forest"]["test"])]
    for name, m in rows:
        print(f"{name:26s} {m['precision']:6.3f} {m['recall']:6.3f} {m['f1']:6.3f} {m['roc_auc']:6.3f} "
              f"{m['pr_auc']:6.3f} {m['false_positive_rate']:6.3f}")
    print("models:", ev["isolation_forest"]["model_version"], "|", ev["random_forest"]["model_version"])
    print("review priority:", ev["review_priority_counts"])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="risk", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["train", "publish", "status"])
    a = ap.parse_args(argv)

    if a.cmd == "train":
        from .pipeline import run
        ev = run()
        _summary(ev)
        print(f"done in {ev['seconds']} s -> data/risk, models/, docs/MODEL_CARD.md")
        return 0

    if a.cmd == "status":
        p = ROOT / "data" / "risk" / "evaluation.json"
        if not p.exists():
            print("no evaluation yet: run  scripts\\risk.cmd train", file=sys.stderr)
            return 1
        _summary(json.loads(p.read_text(encoding="utf-8")))
        return 0

    from src.db import migrate
    from src.db.conn import connect

    from .publish import publish
    conn = connect()
    pending, problems = migrate.status(conn)
    if pending or problems:
        print("migrations not up to date: run  scripts\\db.cmd migrate --apply", *problems, sep="\n", file=sys.stderr)
        return 1
    r = publish(conn)
    print(f"published batch {r['etl_batch_id']} as-of {r['as_of']}: "
          f"{r['risk_scores']} risk_scores, {r['ml_predictions']} ml_predictions")
    print("active models:", ", ".join(r["models"]))
    print("SQL vs Python features, max abs diff:", {k: round(v, 9) for k, v in r["feature_max_abs_diff"].items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())

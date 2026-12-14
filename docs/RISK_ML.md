# Risk Analytics and ML (Phase 5)

> FICTIONAL portfolio simulation. Synthetic data only. The weights, thresholds and policies are experimental prototype
> assumptions. They are not TikTok policy and do not describe TikTok systems.

Results, metrics and limitations are in `docs/MODEL_CARD.md`, which `risk.cmd train` regenerates.

## Commands (PowerShell or cmd, from the project root)

```powershell
.\scripts\risk.cmd train
```

Builds the features, rule score, Isolation Forest and Random Forest. Evaluates them and writes `data\risk\`, `models\` and `docs\MODEL_CARD.md`. Runs locally only (about 80 s).

```powershell
.\scripts\risk.cmd publish
```

Writes the scores, predictions and model registry to Postgres in one transaction. Then it refreshes `mv_seller_features` and compares it with the Python features. Any difference rolls the whole publish back. Needs migration 0002 (`.\scripts\db.cmd migrate --apply`).

```powershell
.\scripts\risk.cmd status
```

Prints the last evaluation. No database needed.

## Flow

1. **Features** (`src/risk/features.py`): one row per seller, 38 features, computed from `data\good-data` up to the as-of date.
   - Transactions: volume, GMV, refund rate, chargeback rate, failed payments, rating, burst ratio.
   - Violations: last 365 and 90 days, severity points, confirmed share, repeats of the same type.
   - Investigations, enforcement and appeals: counts and outcomes.
   - Products: risk category share, removed listings.
   - Seller profile: account age, verification state.
2. **Rule score** (`src/risk/rules.py`, `config/risk_config.yaml`): 0 to 100, made of five components. Each component is scaled to 0..1 with a configurable cap, then weighted.

   | Component | Weight | Input |
   |---|---:|---|
   | Violation frequency | 30% | violations in the last 365 days |
   | Violation severity | 25% | severity points in the last 365 days (low 1 to critical 4) |
   | Transaction anomaly | 20% | the highest of refund rate, chargeback rate and burst ratio above normal; needs at least 10 transactions |
   | Repeat violation | 15% | extra confirmed violations of an already confirmed type |
   | Investigation history | 10% | investigations that confirmed a violation |

   Categories: Low 0–29, Medium 30–49, High 50–79, Critical 80–100. The output also names the top driver for each seller.
3. **Isolation Forest**: unsupervised and fitted on the training split. The score is a percentile against the training population. The top 5% (`contamination`) are flagged.
4. **Random Forest**: classifier against the held-out label `is_high_risk_truth`. It uses balanced class weights. Validation picks max_depth and min_samples_leaf (by PR-AUC) and the decision threshold (by F1). The test split is used once, for the reported metrics.
5. **Review priority**:
   - P1: rule score critical.
   - P2: rule score high, or ML flag plus anomaly.
   - P3: rule score medium, ML flag, or anomaly.
   - P4: everything else.

   This priority orders the human review queue only. It never triggers enforcement.

## Leakage controls

- The label comes from `data\ml_holdout` and the `governance_ml` schema. It is never derived from the rule score.
- These are never used as features: `seller_status`, the watchlist and seller notes. The generator derives them from the hidden archetype. Tests check this.
- Each seller sits in exactly one split (60/20/20, stratified by archetype, fixed seed).
- The transaction-anomaly thresholds come from population percentiles (p90 and p99), not from labels.

## Model versioning

- Artifacts go to `models\<name>\<version>\model.joblib` plus `metadata.json`. The metadata holds params, features, metrics, training batch, sklearn version and the artifact sha256.
- Version format: `<name>-<etl batch>-<hash of params, features, batch and sklearn version>`. The same inputs give the same version.
- `registry.load_model` loads only from `models\` and refuses a file whose sha256 differs. joblib files are pickles: never load one from another source.
- `governance.model_registry` holds one active version per model. `ml_predictions` keeps the predictions of every published version.

## Database objects (migration 0002)

| Object | Purpose |
|---|---|
| `analytics_settings` | One row: the as-of date and batch used by the SQL feature view |
| `model_registry` | Model versions, params, metrics, artifact hash, active flag |
| `risk_scores` | Latest snapshot per seller: rule score, components, top driver, anomaly score, ML probability, priority |
| `ml_predictions` | Score and flag per model version and seller, with the split each seller belonged to |
| `mv_seller_features` | Materialized view with 11 core features in SQL. Refreshed on publish and must equal the Python values. |
| `v_seller_risk`, `v_risk_summary` | Dashboard views (`security_invoker`) |

All four tables have RLS enabled with a select-only policy for `gov_reader`. `anon` and `authenticated` have no access.

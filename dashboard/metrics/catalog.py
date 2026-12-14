"""Semantic model: one definition, formula, direction, source and owner for every dashboard metric.

The dashboard reads tooltips, delta colours and the Data Architecture catalog from here, so a metric is
defined once. Owners are fictional teams of the simulated marketplace.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Metric:
    key: str
    name: str
    definition: str
    formula: str
    unit: str  # count | pct | hours | minutes | ms | score
    direction: str  # up (higher is better) | down (lower is better) | neutral
    source: str
    owner: str
    page: str

    @property
    def help(self) -> str:
        return f"{self.definition}\n\nFormula: {self.formula}\n\nSource: {self.source}"

    @property
    def delta_color(self) -> str:
        return {"up": "normal", "down": "inverse"}.get(self.direction, "off")


_T, _R, _P, _O, _A = ("Trust & Safety Analytics", "Seller Risk", "Product Compliance", "Ops Excellence", "AI Governance")

METRICS: dict[str, Metric] = {m.key: m for m in [
    # executive overview
    Metric("total_sellers", "Total sellers", "Sellers registered before the end of the period.",
           "count(sellers where registration_date < end)", "count", "neutral", "sellers", _T, "overview"),
    Metric("total_products", "Total products", "Listings created before the end of the period.",
           "count(products where listing_date < end)", "count", "neutral", "products", _P, "overview"),
    Metric("total_transactions", "Total transactions", "Orders placed in the period.",
           "count(transactions in period)", "count", "neutral", "transactions", _T, "overview"),
    Metric("total_violations", "Total violations", "Violations detected in the period, any status.",
           "count(violations where violation_date in period)", "count", "down", "violations", _T, "overview"),
    Metric("high_risk_sellers", "High-risk sellers", "Sellers whose latest rule score is in the high or critical band.",
           "count(risk_scores where rule_category in (high, critical))", "count", "down", "risk_scores", _R, "overview"),
    Metric("open_investigations", "Open investigations",
           "Investigations not closed (open, in progress, escalated) that started before the period end. Status is the "
           "current snapshot.", "count(investigations where status <> closed)", "count", "down", "investigations", _T, "overview"),
    Metric("enforcement_rate", "Enforcement rate",
           "Share of violations confirmed in the period that have an enforcement action.",
           "confirmed violations with enforcement / confirmed violations", "pct", "neutral", "violations, enforcement", _T, "overview"),
    Metric("appeal_rate", "Appeal rate", "Share of enforcement actions in the period that the seller appealed.",
           "enforcements with an appeal / enforcements", "pct", "down", "enforcement, appeals", _T, "overview"),
    # seller risk
    Metric("rule_score", "Rule risk score",
           "Explainable 0-100 score: weighted violation frequency, severity, transaction anomaly, repeat violations and "
           "investigation history (docs/RISK_ML.md).", "sum(weight_i x component_i)", "score", "down", "risk_scores", _R, "seller_risk"),
    Metric("p1_sellers", "P1 sellers", "Sellers in review priority P1 (rule category critical). P2 = rule high, or ML flag plus "
           "anomaly; P3 = rule medium, ML flag or anomaly; P4 = rest.", "count(review_priority = P1)", "count", "down",
           "risk_scores", _R, "seller_risk"),
    Metric("anomalous_sellers", "Anomalous sellers", "Sellers the isolation forest marks as anomalous.",
           "count(is_anomaly)", "count", "down", "risk_scores", _R, "seller_risk"),
    Metric("refund_rate", "Refund rate", "Share of transactions with refund_status = refunded.",
           "refunded / transactions", "pct", "down", "transactions", _R, "seller_risk"),
    Metric("chargeback_rate", "Chargeback rate", "Share of transactions with payment_status = chargeback.",
           "chargebacks / transactions", "pct", "down", "transactions", _R, "seller_risk"),
    Metric("ml_precision", "ML precision (test)", "Random forest precision on the held-out test split at the registered threshold.",
           "TP / (TP + FP)", "pct", "up", "model_registry.metrics", _A, "seller_risk"),
    Metric("ml_recall", "ML recall (test)", "Random forest recall on the held-out test split at the registered threshold.",
           "TP / (TP + FN)", "pct", "up", "model_registry.metrics", _A, "seller_risk"),
    # product compliance
    Metric("listings", "Listings", "Listings created before the end of the period.", "count(products)", "count",
           "neutral", "products", _P, "product"),
    Metric("high_risk_listing_share", "High-risk listing share", "Share of listings in policy risk category high or "
           "restricted (fictional policy).", "high + restricted listings / listings", "pct", "down", "products", _P, "product"),
    Metric("violations_per_1k_listings", "Violations per 1k listings",
           "Violations in the period on products of the category, per 1,000 listings of that category.",
           "violations / listings x 1000", "count", "down", "violations, products", _P, "product"),
    Metric("confirmed_violation_rate", "Confirmed violation rate", "Share of violations in the period confirmed after review.",
           "confirmed / violations", "pct", "neutral", "violations", _P, "product"),
    Metric("reversal_rate", "Appeal reversal rate",
           "Share of appeals resolved in the period that were overturned or partially overturned.",
           "(overturned + partially_overturned) / resolved appeals", "pct", "down", "appeals", _T, "investigations"),
    # investigations
    Metric("total_investigations", "Total investigations", "Investigations started in the period.",
           "count(investigations where start in period)", "count", "neutral", "investigations", _T, "investigations"),
    Metric("avg_investigation_hours", "Avg investigation time", "Mean processing hours of investigations closed in the period.",
           "avg(processing_time_hours) where closed", "hours", "down", "investigations", _T, "investigations"),
    Metric("investigation_backlog", "Investigation backlog", "Investigations not closed that started before the period end.",
           "count(status <> closed)", "count", "down", "investigations", _T, "investigations"),
    Metric("investigation_sla", "SLA achievement", "Share of investigations started in the period that met the severity SLA "
           "(critical 24h, high 48h, medium 72h, low 120h). Pending cases are excluded.",
           "met / (met + breached)", "pct", "up", "investigations, ref_sla_target", _T, "investigations"),
    Metric("completion_rate", "Completion rate", "Share of investigations started in the period that are closed.",
           "closed / started", "pct", "up", "investigations", _T, "investigations"),
    # operations
    Metric("avg_processing_minutes", "Avg processing time", "Mean minutes per operational event in the period.",
           "avg(processing_time)", "minutes", "down", "operational_events", _O, "operations"),
    Metric("ops_sla", "SLA achievement", "Share of operational events completed within their process SLA.",
           "met / events", "pct", "up", "operational_events", _O, "operations"),
    Metric("ops_error_rate", "Operational error rate", "Share of events with an error (missing document, mismatch, timeout, "
           "rework, duplicate, system error).", "events with error_type <> none / events", "pct", "down", "operational_events", _O, "operations"),
    Metric("manual_workload", "Manual workload", "Events processed fully manually in the period.",
           "count(automation_status = manual)", "count", "down", "operational_events", _O, "operations"),
    Metric("clean_completion", "Process completion rate", "Share of events completed within SLA and without an error.",
           "events met and error_type = none / events", "pct", "up", "operational_events", _O, "operations"),
    Metric("ops_backlog", "Operational backlog", "Open work items across governance queues at the period end: violations "
           "awaiting triage, listings pending review, open investigations, pending appeals and AI recommendations "
           "pending human review.", "sum(queue items)", "count", "down", "violations, products, investigations, appeals, "
           "human_review_decisions", _O, "operations"),
    # AI automation
    Metric("automation_rate", "Automation rate", "Share of operational events processed automated or semi-automated.",
           "(automated + semi_automated) / events", "pct", "up", "operational_events", _A, "ai"),
    Metric("manual_reduction", "Manual processing reduction", "Change in the manual share against the same window one year "
           "earlier, in percentage points. Positive means less manual work.", "manual share (year ago) - manual share (now)",
           "pct", "up", "operational_events", _A, "ai"),
    Metric("ai_precision", "AI classification precision", "Share of ML-detected violations reviewed in the period that were "
           "confirmed (operational precision).", "confirmed / (confirmed + dismissed) where detection_source = ml_model",
           "pct", "up", "violations", _A, "ai"),
    Metric("false_positive_rate", "False positive rate", "Random forest false positive rate on the held-out test split.",
           "FP / (FP + TN)", "pct", "down", "model_registry.metrics", _A, "ai"),
    Metric("override_rate", "Human override rate", "Share of AI recommendations decided in the period where the reviewer "
           "chose a different action.", "overrides / decided reviews", "pct", "down", "human_review_decisions", _A, "ai"),
    Metric("ai_response_ms", "Avg AI response time", "Mean latency of n8n agent runs logged through the Governance API.",
           "avg(latency_ms)", "ms", "down", "ai_agent_executions", _A, "ai"),
    Metric("agent_success", "Agent execution success rate", "Share of logged agent runs with status success.",
           "success / runs", "pct", "up", "ai_agent_executions", _A, "ai"),
]}

# Alert thresholds (problem rules). Each alert names the page that holds its action.
THRESHOLDS = {
    "investigation_sla_min": 0.85,     # investigation SLA achievement below 85%
    "aged_investigations_max": 0,      # any open investigation older than 7 days
    "violation_growth_max": 0.20,      # a violation type up more than 20% vs previous window ...
    "violation_growth_min_base": 30,   # ... on a base of at least 30 violations
    "reversal_rate_max": 0.15,         # appeal reversal above 15%
    "ops_error_rate_max": 0.06,        # operational error rate above 6%
    "p1_sellers_max": 0,               # any P1 seller
    "hitl_pending_max": 0,             # any AI recommendation waiting for a human
}


def metric(key: str) -> Metric:
    return METRICS[key]

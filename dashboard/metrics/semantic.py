"""Semantic layer: the reader picks a base, a metric and a dimension; the app composes SQL from allow-listed parts.

Only keys chosen from these dictionaries reach the query; every SQL fragment below is a constant written here.
Filter values travel as bound parameters (%(start)s, %(seller)s, ...), the same ones the fixed queries use.
No user text is ever placed into SQL, so this is not free-form SQL generation.
"""
from __future__ import annotations

from dataclasses import dataclass

from dashboard.queries import sql as q


@dataclass(frozen=True)
class Base:
    name: str
    source: str  # FROM clause (constant)
    date: str  # date column for the period
    where: str  # constant filter fragment with bound parameters
    dims: dict[str, str]
    metrics: dict[str, str]
    owner: str


MONTH = "date_trunc('month', {d})::date"

BASES: dict[str, Base] = {
    "violations": Base(
        "Violations", "violations v", "v.violation_date", q._w("v", q._SELLER, q._RISK, q._CAT_VIA_PRODUCT, q._VTYPE),
        {"month": MONTH.format(d="v.violation_date"), "violation_type": "v.violation_type",
         "violation_severity": "v.violation_severity", "violation_status": "v.violation_status",
         "detection_source": "v.detection_source",
         "product_category": "(select p.product_category from products p where p.product_id = v.product_id)",
         "seller_country": "(select coalesce(s.country, 'Unknown') from sellers s where s.seller_id = v.seller_id)"},
        {"violations": "count(*)", "confirmed_rate": "avg((v.violation_status = 'confirmed')::int)::float",
         "sellers_involved": "count(distinct v.seller_id)"},
        "Trust & Safety Analytics"),
    "transactions": Base(
        "Transactions", "transactions t", "t.transaction_date", q.TXN_WHERE,
        {"month": MONTH.format(d="t.transaction_date"), "payment_status": "coalesce(t.payment_status, 'unknown')",
         "refund_status": "t.refund_status",
         "product_category": "(select p.product_category from products p where p.product_id = t.product_id)",
         "seller_country": "(select coalesce(s.country, 'Unknown') from sellers s where s.seller_id = t.seller_id)"},
        {"transactions": "count(*)", "gmv": "sum(t.order_value)::float",
         "refund_rate": "avg((t.refund_status = 'refunded')::int)::float",
         "chargeback_rate": "avg((t.payment_status = 'chargeback')::int)::float",
         "avg_rating": "avg(t.customer_rating)::float"},
        "Seller Risk"),
    "investigations": Base(
        "Investigations", "investigations i join violations v using (violation_id) "
                          "left join investigators g using (investigator_id)", "i.investigation_start",
        q._w("v", q._SELLER, q._RISK, q._CAT_VIA_PRODUCT, q._VTYPE) + " and " + q._w("g", q._TEAM_INV)
        + " and " + q._w("i", q._INV_STATUS),
        {"month": MONTH.format(d="i.investigation_start"), "investigation_status": "i.investigation_status",
         "investigation_result": "coalesce(i.investigation_result, 'pending')", "sla_status": "i.sla_status",
         "team": "coalesce(g.team, 'Unassigned')", "violation_severity": "v.violation_severity",
         "violation_type": "v.violation_type"},
        {"investigations": "count(*)",
         "avg_hours": "avg(i.processing_time_hours) filter (where i.investigation_status = 'closed')::float",
         "sla_met_rate": "(count(*) filter (where i.sla_status = 'met'))::float / "
                         "nullif(count(*) filter (where i.sla_status in ('met', 'breached')), 0)"},
        "Trust & Safety Analytics"),
    "operations": Base(
        "Operational events", "operational_events o", "o.event_timestamp", q.OPS_WHERE,
        {"month": MONTH.format(d="o.event_timestamp"), "process_name": "o.process_name", "assigned_team": "o.assigned_team",
         "automation_status": "o.automation_status", "error_type": "o.error_type", "sla_status": "o.sla_status"},
        {"events": "count(*)", "avg_minutes": "avg(o.processing_time)::float",
         "error_rate": "avg((o.error_type <> 'none')::int)::float",
         "breach_rate": "avg((o.sla_status = 'breached')::int)::float",
         "manual_share": "avg((o.automation_status = 'manual')::int)::float"},
        "Ops Excellence"),
}

RATE_METRICS = {"confirmed_rate", "refund_rate", "chargeback_rate", "sla_met_rate", "error_rate", "breach_rate",
                "manual_share"}


def build(base: str, metric: str, dim: str) -> str:
    """Compose the query text from allow-listed keys. Raises KeyError on anything else."""
    b = BASES[base]
    m, d = b.metrics[metric], b.dims[dim]
    return (f"select {d} as dimension, {m} as value\nfrom {b.source}\n"
            f"where {b.date} >= %(start)s and {b.date} < %(end)s\n  and {b.where}\n"
            "group by 1 order by 1 nulls last limit 500")

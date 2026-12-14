"""Canonical entity contracts (pandera) and per-entity cleaning rules. The ETL owns these; they do not import the generator."""
from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd
import pandera.pandas as pa

from .normalize import ID_PATTERNS

MIN_DATE = pd.Timestamp("2015-01-01")

ALLOWED = {
    "seller_status": {"active", "inactive", "suspended", "banned", "under_review"},
    "verification_status": {"verified", "pending", "unverified", "rejected"},
    "listing_status": {"active", "removed", "pending_review", "delisted"},
    "policy_risk_category": {"low", "medium", "high", "restricted"},
    "payment_status": {"paid", "chargeback", "failed", "pending"},
    "refund_status": {"none", "requested", "refunded", "rejected"},
    "violation_type": {"counterfeit", "prohibited_item", "misleading_description", "price_manipulation", "fake_reviews",
                       "transaction_fraud", "ip_infringement", "unsafe_product", "restricted_category", "off_platform_transaction"},
    "violation_severity": {"low", "medium", "high", "critical"},
    "detection_source": {"ml_model", "rule_engine", "user_report", "manual_review", "brand_report"},
    "violation_status": {"open", "under_review", "confirmed", "dismissed"},
    "investigation_status": {"open", "in_progress", "closed", "escalated"},
    "investigation_result": {"violation_confirmed", "no_violation", "insufficient_evidence", "escalated"},
    "inv_sla_status": {"met", "breached", "pending"},
    "enforcement_type": {"warning", "listing_removal", "product_restriction", "fund_hold", "temporary_suspension", "permanent_ban"},
    "enforcement_status": {"active", "completed", "reversed"},
    "appeal_status": {"pending", "under_review", "resolved"},
    "reviewer_decision": {"upheld", "overturned", "partially_overturned"},
    "process_name": {"listing_review", "seller_verification", "violation_triage", "investigation_case_work",
                     "enforcement_execution", "appeal_review", "report_generation", "data_sync"},
    "ops_sla_status": {"met", "breached"},
    "automation_status": {"manual", "semi_automated", "automated"},
    "error_type": {"none", "data_mismatch", "timeout", "missing_document", "system_error", "manual_rework", "duplicate_case"},
    "kyc_status": {"verified", "pending", "unverified", "rejected"},
}


def _id(kind, nullable=False):
    return pa.Column(None, nullable=nullable, checks=pa.Check.str_matches(ID_PATTERNS[kind]))


def _enum(key, nullable=False):
    return pa.Column(None, nullable=nullable, checks=pa.Check.isin(sorted(ALLOWED[key])))


def _date(as_of, nullable=False):
    return pa.Column(None, nullable=nullable, checks=[pa.Check.ge(MIN_DATE), pa.Check.le(as_of + pd.Timedelta(days=1))])


def _text(nullable=False):
    return pa.Column(None, nullable=nullable)


def _num(nullable=False, **bounds):
    checks = []
    if "gt" in bounds:
        checks.append(pa.Check.gt(bounds["gt"]))
    if "ge" in bounds:
        checks.append(pa.Check.ge(bounds["ge"]))
    if "le" in bounds:
        checks.append(pa.Check.le(bounds["le"]))
    return pa.Column(None, nullable=nullable, checks=checks)


@dataclass
class EntitySpec:
    name: str
    key: str
    id_cols: dict            # column -> id kind
    enum_cols: dict          # column -> ALLOWED key
    text_cols: list = field(default_factory=list)
    category_cols: list = field(default_factory=list)
    natural_key: list | None = None  # business duplicate detection (different id, same real-world record)
    role: str = "entity"     # entity | reference | holdout


SPECS = {
    "sellers": EntitySpec("sellers", "seller_id", {"seller_id": "seller"},
                          {"seller_status": "seller_status", "verification_status": "verification_status"},
                          ["seller_name", "seller_location", "country"], ["seller_category"]),
    "products": EntitySpec("products", "product_id", {"product_id": "product", "seller_id": "seller"},
                           {"listing_status": "listing_status", "policy_risk_category": "policy_risk_category"},
                           ["product_name", "product_description"], ["product_category"]),
    "transactions": EntitySpec("transactions", "transaction_id",
                               {"transaction_id": "transaction", "seller_id": "seller", "product_id": "product"},
                               {"payment_status": "payment_status", "refund_status": "refund_status"}),
    "violations": EntitySpec("violations", "violation_id", {"violation_id": "violation", "seller_id": "seller", "product_id": "product"},
                             {"violation_type": "violation_type", "violation_severity": "violation_severity",
                              "detection_source": "detection_source", "violation_status": "violation_status"}),
    "investigations": EntitySpec("investigations", "investigation_id",
                                 {"investigation_id": "investigation", "violation_id": "violation", "investigator_id": "investigator"},
                                 {"investigation_status": "investigation_status", "investigation_result": "investigation_result",
                                  "sla_status": "inv_sla_status"},
                                 natural_key=["violation_id", "investigation_start"]),
    "enforcement": EntitySpec("enforcement", "enforcement_id",
                              {"enforcement_id": "enforcement", "seller_id": "seller", "violation_id": "violation"},
                              {"enforcement_type": "enforcement_type", "enforcement_status": "enforcement_status"},
                              ["enforcement_reason"]),
    "appeals": EntitySpec("appeals", "appeal_id", {"appeal_id": "appeal", "seller_id": "seller", "enforcement_id": "enforcement"},
                          {"appeal_status": "appeal_status", "reviewer_decision": "reviewer_decision"}, ["appeal_reason"]),
    "operational_events": EntitySpec("operational_events", "event_id", {"event_id": "event"},
                                     {"process_name": "process_name", "sla_status": "ops_sla_status",
                                      "automation_status": "automation_status", "error_type": "error_type"},
                                     ["assigned_team"]),
    "investigators": EntitySpec("investigators", "investigator_id", {"investigator_id": "investigator"}, {}, ["team"], role="reference"),
    "seller_kyc_checks": EntitySpec("seller_kyc_checks", "", {"seller_id": "seller"}, {"kyc_status": "kyc_status"},
                                    ["kyc_document"], role="reference"),
    "seller_watchlist": EntitySpec("seller_watchlist", "seller_id", {"seller_id": "seller"}, {}, ["seller_name", "seller_location"], role="reference"),
    "seller_notes": EntitySpec("seller_notes", "", {"seller_id": "seller"}, {}, ["reviewer_note"], role="reference"),
    "ref_violation_type": EntitySpec("ref_violation_type", "code", {}, {"code": "violation_type"}, ["policy_ref"], role="reference"),
    "ref_sla_target": EntitySpec("ref_sla_target", "severity", {}, {"severity": "violation_severity"}, role="reference"),
    "ml_holdout_seller_labels": EntitySpec("ml_holdout_seller_labels", "seller_id", {"seller_id": "seller"}, {}, ["true_archetype"], role="holdout"),
    "ml_holdout_violation_labels": EntitySpec("ml_holdout_violation_labels", "violation_id", {"violation_id": "violation"}, {},
                                              ["decision_channel"], role="holdout"),
}


def schema(entity: str, as_of: pd.Timestamp) -> pa.DataFrameSchema:
    S = {
        "sellers": {
            "seller_id": _id("seller"), "seller_name": _text(), "registration_date": _date(as_of),
            "seller_location": _text(True), "country": _text(True), "seller_category": _text(),
            "seller_status": _enum("seller_status"), "verification_status": _enum("verification_status", True),
            "account_age_days": _num(True, ge=0),
        },
        "products": {
            "product_id": _id("product"), "seller_id": _id("seller"), "product_name": _text(), "product_category": _text(),
            "product_description": _text(True), "listing_status": _enum("listing_status"),
            "product_price": _num(True, gt=0, le=100000), "listing_date": _date(as_of),
            "policy_risk_category": _enum("policy_risk_category"),
        },
        "transactions": {
            "transaction_id": _id("transaction"), "seller_id": _id("seller"), "product_id": _id("product"),
            "transaction_date": _date(as_of), "order_value": _num(gt=0, le=1_000_000),
            "payment_status": _enum("payment_status", True), "refund_status": _enum("refund_status"),
            "transaction_frequency": _num(ge=1), "customer_rating": _num(True, ge=1, le=5),
        },
        "violations": {
            "violation_id": _id("violation"), "seller_id": _id("seller"), "product_id": _id("product", True),
            "violation_type": _enum("violation_type"), "violation_severity": _enum("violation_severity"),
            "detection_source": _enum("detection_source"), "violation_date": _date(as_of), "violation_status": _enum("violation_status"),
        },
        "investigations": {
            "investigation_id": _id("investigation"), "violation_id": _id("violation"), "investigator_id": _id("investigator", True),
            "investigation_start": _date(as_of), "investigation_end": _date(as_of, True),
            "investigation_status": _enum("investigation_status"), "investigation_result": _enum("investigation_result", True),
            "processing_time_hours": _num(True, ge=0), "sla_status": _enum("inv_sla_status"),
        },
        "enforcement": {
            "enforcement_id": _id("enforcement"), "seller_id": _id("seller"), "violation_id": _id("violation", True),
            "enforcement_type": _enum("enforcement_type"), "enforcement_date": _date(as_of),
            "enforcement_status": _enum("enforcement_status"), "enforcement_reason": _text(True),
        },
        "appeals": {
            "appeal_id": _id("appeal"), "seller_id": _id("seller"), "enforcement_id": _id("enforcement"), "appeal_date": _date(as_of),
            "appeal_reason": _text(True), "appeal_status": _enum("appeal_status"), "reviewer_decision": _enum("reviewer_decision", True),
        },
        "operational_events": {
            "event_id": _id("event"), "event_timestamp": _date(as_of), "process_name": _enum("process_name"),
            "assigned_team": _text(), "processing_time": _num(ge=0), "sla_status": _enum("ops_sla_status"),
            "automation_status": _enum("automation_status"), "error_type": _enum("error_type"),
        },
        "investigators": {"investigator_id": _id("investigator"), "team": _text(), "hire_wave": _num(True, ge=2000, le=2100)},
        "seller_kyc_checks": {"seller_id": _id("seller"), "kyc_status": _enum("kyc_status", True), "kyc_document": _text(),
                              "checked_at": _date(as_of, True)},
        "seller_watchlist": {"seller_id": _id("seller"), "seller_name": _text(True), "seller_location": _text(True)},
        "seller_notes": {"seller_id": _id("seller"), "note_date": _date(as_of), "reviewer_note": _text()},
        "ref_violation_type": {"code": _enum("violation_type"), "policy_ref": _text()},
        "ref_sla_target": {"severity": _enum("violation_severity"), "target_hours": _num(gt=0)},
        "ml_holdout_seller_labels": {"seller_id": _id("seller"), "true_archetype": _text(), "is_high_risk_truth": _num(ge=0, le=1)},
        "ml_holdout_violation_labels": {"violation_id": _id("violation"), "is_true_violation": _num(ge=0, le=1),
                                        "decision_channel": _text()},
    }[entity]
    checks = []
    if entity == "investigations":
        checks.append(pa.Check(lambda d: d["investigation_end"].isna() | (d["investigation_end"] >= d["investigation_start"]),
                               name="end_before_start"))
        checks.append(pa.Check(lambda d: ~d["investigation_status"].eq("closed") | d["investigation_result"].notna(),
                               name="closed_without_result"))
    return pa.DataFrameSchema(S, checks=checks, strict=False, coerce=False)

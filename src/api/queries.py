"""Fixed, parameterized SQL for the governance API. No SQL text ever comes from a request or a model.

Every function takes a cursor (RealDictCursor) and validated arguments, and returns plain dicts.
Each result carries an `evidence` list of record references ("violation:V000123") that agents must cite.
"""
from __future__ import annotations

import re
from datetime import date

from psycopg2 import sql

FICTIONAL = "Fictional simulation: synthetic data and fictional policies. Not TikTok data, systems or policy."
DOC_TYPES = ("policy", "sop", "operational_report", "incident_report", "rca", "investigation_report",
             "reviewer_feedback", "email_internal", "email_appeal")
SEVERE_ACTIONS = ("temporary_suspension", "permanent_ban")
RESTRICTIVE_ACTIONS = ("fund_hold", "listing_removal", "product_restriction")
NO_REVIEW_ACTIONS = ("none", "monitor", "request_information")


def _one(cur, q, args=()) -> dict | None:
    cur.execute(q, args)
    r = cur.fetchone()
    return dict(r) if r else None


def _all(cur, q, args=()) -> list[dict]:
    cur.execute(q, args)
    return [dict(r) for r in cur.fetchall()]


def as_of(cur) -> date:
    r = _one(cur, "select as_of from governance.analytics_settings")
    if not r:
        raise LookupError("analytics_settings is empty: run  scripts\\risk.cmd publish")
    return r["as_of"]


def seller_exists(cur, seller_id: str) -> bool:
    return _one(cur, "select 1 as x from governance.sellers where seller_id = %s", (seller_id,)) is not None


# ----------------------------------------------------------------------------- risk
def seller_risk(cur, seller_id: str) -> dict | None:
    r = _one(cur, """select seller_id, seller_name, seller_category, country, verification_status, seller_status,
                            txn_count, gmv, refund_rate, chargeback_rate, violation_count, confirmed_violation_count,
                            enforcement_count, rule_score, rule_category, top_driver,
                            comp_violation_frequency, comp_violation_severity, comp_transaction_anomaly,
                            comp_repeat_violation, comp_investigation_history,
                            anomaly_score, is_anomaly, ml_probability, ml_flag, review_priority,
                            if_model_version, rf_model_version, scored_as_of
                     from governance.v_seller_risk where seller_id = %s""", (seller_id,))
    if r:
        r["evidence"] = [f"risk_score:{seller_id}", f"model:{r['rf_model_version']}", f"model:{r['if_model_version']}"]
        r["note"] = ("rule_score is a configurable rule-based score (0-100); ml_probability comes from a model trained "
                     "on synthetic labels; anomaly_score is a percentile. All are review signals, not decisions.")
    return r


def risk_queue(cur, priority: str | None, category: str | None, limit: int) -> dict:
    rows = _all(cur, """select seller_id, seller_name, rule_score, rule_category, top_driver, ml_probability,
                               anomaly_score, is_anomaly, review_priority, violation_count, enforcement_count
                        from governance.v_seller_risk
                        where (%(p)s::text is null or review_priority = %(p)s)
                          and (%(c)s::text is null or rule_category = %(c)s)
                        order by review_priority, rule_score desc, ml_probability desc, seller_id
                        limit %(n)s""", {"p": priority, "c": category, "n": limit})
    summary = _all(cur, "select * from governance.v_risk_summary order by review_priority, rule_category")
    return {"sellers": rows, "summary": summary, "evidence": [f"risk_score:{r['seller_id']}" for r in rows]}


# ----------------------------------------------------------------------------- investigation
def seller_profile(cur, seller_id: str) -> dict | None:
    risk = seller_risk(cur, seller_id)
    if not risk:
        return None
    d = as_of(cur)
    p = {"s": seller_id, "d": d}
    txn = _all(cur, """with t as (select * from governance.transactions where seller_id = %(s)s
                                  and transaction_date < (%(d)s::date + 1)),
                       w as (select * from (values ('90d', 90), ('365d', 365), ('all', 100000)) v(label, days))
                       select w.label, count(t.*) as transactions, coalesce(sum(t.order_value), 0) as gmv,
                              avg((t.refund_status = 'refunded')::int)::numeric(6,4) as refund_rate,
                              avg((t.payment_status = 'chargeback')::int)::numeric(6,4) as chargeback_rate,
                              avg((t.payment_status = 'failed')::int)::numeric(6,4) as failed_payment_rate,
                              avg(t.customer_rating)::numeric(4,2) as avg_rating
                       from w left join t on t.transaction_date >= (%(d)s::date + 1) - w.days
                       group by w.label order by min(w.days)""", p)
    busiest = _one(cur, """select transaction_date::date as day, count(*) as transactions
                           from governance.transactions where seller_id = %(s)s
                           group by 1 order by 2 desc, 1 desc limit 1""", p)
    vio_by_type = _all(cur, """select violation_type, count(*) as total,
                                      count(*) filter (where violation_status = 'confirmed') as confirmed,
                                      count(*) filter (where violation_status = 'dismissed') as dismissed,
                                      max(violation_date)::date as latest
                               from governance.violations where seller_id = %(s)s
                               group by 1 order by 2 desc""", p)
    vio = _all(cur, """select violation_id, violation_date::date as date, violation_type, violation_severity,
                              detection_source, violation_status, product_id
                       from governance.violations where seller_id = %(s)s
                       order by violation_date desc, violation_id limit 15""", p)
    inv = _all(cur, """select i.investigation_result as result, count(*) as investigations,
                              count(*) filter (where i.sla_status = 'breached') as sla_breached,
                              avg(i.processing_time_hours)::numeric(8,1) as avg_hours
                       from governance.investigations i join governance.violations v using (violation_id)
                       where v.seller_id = %(s)s group by 1 order by 2 desc""", p)
    enf = _all(cur, """select enforcement_id, enforcement_date::date as date, enforcement_type, enforcement_status,
                              enforcement_reason, violation_id
                       from governance.enforcement where seller_id = %(s)s
                       order by enforcement_date desc, enforcement_id limit 10""", p)
    app = _all(cur, """select appeal_id, appeal_date::date as date, appeal_status, reviewer_decision, appeal_reason,
                              enforcement_id
                       from governance.appeals where seller_id = %(s)s
                       order by appeal_date desc, appeal_id limit 10""", p)
    ev = [f"seller:{seller_id}", *risk["evidence"], *(f"violation:{r['violation_id']}" for r in vio),
          *(f"enforcement:{r['enforcement_id']}" for r in enf), *(f"appeal:{r['appeal_id']}" for r in app),
          f"transactions:{seller_id}"]
    return {"as_of": d, "risk": risk, "transactions": txn, "busiest_day": busiest,
            "violations_by_type": vio_by_type, "recent_violations": vio, "investigations_by_result": inv,
            "recent_enforcement": enf, "recent_appeals": app, "evidence": ev}


def seller_products(cur, seller_id: str, limit: int) -> list[dict]:
    rows = _all(cur, """select p.product_id, p.product_name, p.product_category, p.policy_risk_category,
                               p.listing_status, p.product_price, left(p.product_description, 600) as product_description,
                               count(v.violation_id) as violations,
                               string_agg(distinct v.violation_type, ', ') as violation_types
                        from governance.products p
                        left join governance.violations v on v.product_id = p.product_id
                        where p.seller_id = %s
                        group by p.product_id
                        order by count(v.violation_id) desc,
                                 array_position(array['restricted','high','medium','low'], p.policy_risk_category),
                                 p.product_id
                        limit %s""", (seller_id, limit))
    for r in rows:
        r["evidence"] = f"product:{r['product_id']}"
    return rows


# ----------------------------------------------------------------------------- policy retrieval
_FTS = """select c.chunk_id, c.doc_id, c.chunk_no, c.title, c.doc_type, c.policy_codes, d.is_marked_fictional,
                 ts_rank_cd(to_tsvector('english', c.title || ' ' || c.text), q)::numeric(8,4) as rank,
                 ts_headline('english', c.text, q, 'MaxWords=45, MinWords=15, MaxFragments=2, StartSel=[, StopSel=]')
                   as snippet,
                 left(c.text, 1500) as text
          from governance.document_chunks c join governance.documents d using (doc_id), {tsq} q
          where to_tsvector('english', c.title || ' ' || c.text) @@ q and c.doc_type = any(%(types)s)
          order by rank desc, c.chunk_id limit %(n)s"""


def policy_search(cur, query: str, doc_types: list[str], limit: int) -> dict:
    """Full-text search. First all words must match (websearch syntax); if nothing matches, any word may match."""
    args = {"q": query, "types": doc_types, "n": limit}
    rows = _all(cur, sql.SQL(_FTS).format(tsq=sql.SQL("websearch_to_tsquery('english', %(q)s)")), args)
    mode = "all_words"
    if not rows:
        words = re.findall(r"[A-Za-z0-9]{3,}", query)[:12]  # letters/digits only, so the tsquery syntax is safe
        if words:
            args["q"] = " | ".join(words)
            rows = _all(cur, sql.SQL(_FTS).format(tsq=sql.SQL("to_tsquery('english', %(q)s)")), args)
            mode = "any_word"
    out = {"query": query, "match_mode": mode, "results": rows, "evidence": [f"doc_chunk:{r['chunk_id']}" for r in rows],
           "note": FICTIONAL}
    if not rows:  # say what exists, so an agent can stop instead of guessing other words until its step limit
        out["message"] = "No document contains these words. available_documents lists what can be searched."
        out["available_documents"] = _all(cur, """select distinct title, policy_codes from governance.document_chunks
                                                  where doc_type = any(%(types)s) order by title limit 40""",
                                          {"types": doc_types})
    return out


def policy_by_code(cur, code: str) -> dict:
    rows = _all(cur, """select chunk_id, doc_id, chunk_no, title, doc_type, policy_codes, left(text, 2500) as text
                        from governance.document_chunks
                        where %s = any(string_to_array(policy_codes, ',')) and doc_type in ('policy', 'sop')
                        order by doc_id, chunk_no limit 20""", (code,))
    return {"policy_code": code, "results": rows, "evidence": [f"doc_chunk:{r['chunk_id']}" for r in rows],
            "note": FICTIONAL}


# ----------------------------------------------------------------------------- root cause analysis
_DIMS = {  # allow-list: request values never become identifiers
    "violation_type": ("violations", "violation_date"),
    "detection_source": ("violations", "violation_date"),
    "violation_severity": ("violations", "violation_date"),
    "process_name": ("operational_events", "event_timestamp"),
    "error_type": ("operational_events", "event_timestamp"),
}


def _compare(cur, dim: str, cur_start: date, cur_end: date, prev_start: date) -> list[dict]:
    table, col = _DIMS[dim]
    q = sql.SQL("""select {dim} as value,
                          count(*) filter (where {col} >= %(cs)s) as current,
                          count(*) filter (where {col} < %(cs)s) as previous
                   from governance.{tbl} where {col} >= %(ps)s and {col} < %(ce)s
                   group by 1 order by 2 desc""").format(dim=sql.Identifier(dim), col=sql.Identifier(col),
                                                         tbl=sql.Identifier(table))
    rows = _all(cur, q, {"cs": cur_start, "ce": cur_end, "ps": prev_start})
    for r in rows:
        r["change"] = r["current"] - r["previous"]
        r["change_pct"] = round(100 * r["change"] / r["previous"], 1) if r["previous"] else None
    return rows


def _month_bounds(month: str | None, ref: date) -> tuple[date, date, date]:
    y, m = (int(x) for x in month.split("-")) if month else (ref.year, ref.month)
    start = date(y, m, 1)
    end = date(y + (m == 12), m % 12 + 1, 1)
    prev = date(y - (m == 1), (m - 2) % 12 + 1, 1)
    return start, end, prev


def operations_metrics(cur, month: str | None) -> dict:
    d = as_of(cur)
    cs, ce, ps = _month_bounds(month, d)
    p = {"cs": cs, "ce": ce, "ps": ps}
    totals = _one(cur, """select count(*) filter (where violation_date >= %(cs)s) as violations_current,
                                 count(*) filter (where violation_date < %(cs)s) as violations_previous,
                                 avg((violation_status = 'confirmed')::int) filter (where violation_date >= %(cs)s)::numeric(5,4) as confirmed_share_current,
                                 avg((violation_status = 'confirmed')::int) filter (where violation_date < %(cs)s)::numeric(5,4) as confirmed_share_previous,
                                 avg((violation_status = 'dismissed')::int) filter (where violation_date >= %(cs)s)::numeric(5,4) as dismissed_share_current,
                                 avg((violation_status = 'dismissed')::int) filter (where violation_date < %(cs)s)::numeric(5,4) as dismissed_share_previous
                          from governance.violations where violation_date >= %(ps)s and violation_date < %(ce)s""", p)
    dismissal_by_category = _all(cur, """select p.product_category, v.detection_source, count(*) as violations,
                                                avg((v.violation_status = 'dismissed')::int)::numeric(5,4) as dismissed_share
                                         from governance.violations v join governance.products p using (product_id)
                                         where v.violation_date >= %(cs)s and v.violation_date < %(ce)s
                                         group by 1, 2 having count(*) >= 20
                                         order by 4 desc, 3 desc limit 8""", p)
    inv = _all(cur, """select case when i.investigation_start >= %(cs)s then 'current' else 'previous' end as period,
                              count(*) as investigations,
                              percentile_cont(0.5) within group (order by i.processing_time_hours)::numeric(8,1) as median_hours,
                              avg((i.sla_status = 'breached')::int)::numeric(5,4) as sla_breach_rate,
                              count(*) filter (where i.investigator_id is null
                                               or i.investigator_id not in (select investigator_id from governance.investigators))
                                as unknown_investigator
                       from governance.investigations i
                       where i.investigation_start >= %(ps)s and i.investigation_start < %(ce)s
                       group by 1 order by 1""", p)
    teams = _all(cur, """select coalesce(r.team, 'unknown') as team, count(*) as investigations,
                                avg(i.processing_time_hours)::numeric(8,1) as avg_hours,
                                avg((i.sla_status = 'breached')::int)::numeric(5,4) as sla_breach_rate
                         from governance.investigations i left join governance.investigators r using (investigator_id)
                         where i.investigation_start >= %(cs)s and i.investigation_start < %(ce)s
                         group by 1 order by 4 desc""", p)
    slow = _all(cur, """select i.investigator_id, count(*) as investigations,
                               avg(i.processing_time_hours)::numeric(8,1) as avg_hours,
                               avg((i.sla_status = 'breached')::int)::numeric(5,4) as sla_breach_rate
                        from governance.investigations i
                        where i.investigation_start >= %(cs)s and i.investigation_start < %(ce)s
                          and i.investigator_id is not null
                        group by 1 having count(*) >= 5 order by 4 desc, 3 desc limit 5""", p)
    ops = _all(cur, """select process_name,
                              count(*) filter (where event_timestamp >= %(cs)s) as events_current,
                              avg(processing_time) filter (where event_timestamp >= %(cs)s)::numeric(8,2) as avg_time_current,
                              avg(processing_time) filter (where event_timestamp < %(cs)s)::numeric(8,2) as avg_time_previous,
                              avg((sla_status = 'breached')::int) filter (where event_timestamp >= %(cs)s)::numeric(5,4) as breach_rate_current,
                              avg((sla_status = 'breached')::int) filter (where event_timestamp < %(cs)s)::numeric(5,4) as breach_rate_previous,
                              avg((error_type <> 'none')::int) filter (where event_timestamp >= %(cs)s)::numeric(5,4) as error_rate_current,
                              avg((error_type <> 'none')::int) filter (where event_timestamp < %(cs)s)::numeric(5,4) as error_rate_previous
                       from governance.operational_events
                       where event_timestamp >= %(ps)s and event_timestamp < %(ce)s
                       group by 1 order by 1""", p)
    appeals = _all(cur, """select case when appeal_date >= %(cs)s then 'current' else 'previous' end as period,
                                  count(*) as appeals,
                                  avg((reviewer_decision in ('overturned', 'partially_overturned'))::int)
                                    filter (where reviewer_decision is not null)::numeric(5,4) as overturn_rate
                           from governance.appeals where appeal_date >= %(ps)s and appeal_date < %(ce)s
                           group by 1 order by 1""", p)
    return {
        "period": {"current": [cs, ce], "previous": [ps, cs], "data_as_of": d,
                   "partial_month": ce > d},
        "violations": {"totals": totals,
                       "by_type": _compare(cur, "violation_type", cs, ce, ps),
                       "by_detection_source": _compare(cur, "detection_source", cs, ce, ps),
                       "by_severity": _compare(cur, "violation_severity", cs, ce, ps),
                       "dismissal_by_category_and_source": dismissal_by_category},
        "investigations": {"summary": inv, "by_team": teams, "slowest_investigators": slow},
        "operations": {"by_process": ops, "errors": _compare(cur, "error_type", cs, ce, ps)},
        "appeals": appeals,
        "evidence": [f"metric:operations:{cs:%Y-%m}"],
        "note": "Measured metrics only. Any cause is a hypothesis until confirmed. " + FICTIONAL,
    }


# ----------------------------------------------------------------------------- reports
def _window_metrics(cur, start: date, end: date) -> dict:
    p = {"s": start, "e": end}
    return {
        "violations": _one(cur, """select count(*) as total,
                                          count(*) filter (where violation_severity in ('high', 'critical')) as high_or_critical,
                                          count(*) filter (where violation_status = 'confirmed') as confirmed
                                   from governance.violations where violation_date >= %(s)s and violation_date < %(e)s""", p),
        "investigations": _one(cur, """select count(*) filter (where investigation_start >= %(s)s and investigation_start < %(e)s) as opened,
                                              count(*) filter (where investigation_end >= %(s)s and investigation_end < %(e)s) as closed,
                                              count(*) filter (where investigation_end >= %(s)s and investigation_end < %(e)s
                                                               and sla_status = 'breached') as closed_breached
                                       from governance.investigations""", p),
        "enforcement": _all(cur, """select enforcement_type, count(*) as actions from governance.enforcement
                                    where enforcement_date >= %(s)s and enforcement_date < %(e)s group by 1 order by 2 desc""", p),
        "appeals": _one(cur, """select count(*) as filed from governance.appeals
                                where appeal_date >= %(s)s and appeal_date < %(e)s""", p),
        "operations": _one(cur, """select count(*) as events,
                                          avg((sla_status = 'breached')::int)::numeric(5,4) as sla_breach_rate,
                                          avg((error_type <> 'none')::int)::numeric(5,4) as error_rate
                                   from governance.operational_events
                                   where event_timestamp >= %(s)s and event_timestamp < %(e)s""", p),
    }


def report(cur, kind: str) -> dict:
    from datetime import timedelta
    d = as_of(cur)
    day_end = d + timedelta(days=1)
    out: dict = {"report": kind, "data_as_of": d, "note": FICTIONAL}
    if kind == "daily":
        out["day"] = d
        out["metrics"] = _window_metrics(cur, d, day_end)
        out["review_queue"] = _one(cur, """select count(*) filter (where status = 'pending') as pending,
                                                  count(*) filter (where status = 'pending' and review_priority = 'critical') as pending_critical
                                           from governance.human_review_decisions""")
    elif kind == "weekly":
        cur_start, prev_start = day_end - timedelta(days=7), day_end - timedelta(days=14)
        out["current_week"] = {"from": cur_start, "to": d, **_window_metrics(cur, cur_start, day_end)}
        out["previous_week"] = {"from": prev_start, "to": cur_start - timedelta(days=1),
                                **_window_metrics(cur, prev_start, cur_start)}
    elif kind == "high_risk":
        q = risk_queue(cur, None, None, 20)
        out["summary"], out["top_sellers"] = q["summary"], q["sellers"]
        out["evidence"] = q["evidence"]
    elif kind == "sla":
        start = date(d.year - (d.month <= 6), (d.month - 7) % 12 + 1, 1)
        out["investigations_by_severity"] = _all(cur, """
            select v.violation_severity as severity, t.target_hours, count(*) as investigations,
                   avg(i.processing_time_hours)::numeric(8,1) as avg_hours,
                   avg((i.sla_status = 'breached')::int) filter (where i.sla_status <> 'pending')::numeric(5,4) as breach_rate
            from governance.investigations i join governance.violations v using (violation_id)
            left join governance.ref_sla_target t on t.severity = v.violation_severity
            where i.investigation_start >= %s group by 1, 2 order by 2""", (start,))
        out["operations_by_month"] = _all(cur, """
            select date_trunc('month', event_timestamp)::date as month, count(*) as events,
                   avg((sla_status = 'breached')::int)::numeric(5,4) as sla_breach_rate
            from governance.operational_events where event_timestamp >= %s group by 1 order by 1""", (start,))
        out["from"] = start
    elif kind == "automation":
        start = date(d.year - (d.month <= 6), (d.month - 7) % 12 + 1, 1)
        out["from"] = start
        out["operations_by_automation"] = _all(cur, """
            select automation_status, count(*) as events, avg(processing_time)::numeric(8,2) as avg_time,
                   avg((sla_status = 'breached')::int)::numeric(5,4) as sla_breach_rate,
                   avg((error_type <> 'none')::int)::numeric(5,4) as error_rate
            from governance.operational_events where event_timestamp >= %s group by 1 order by 1""", (start,))
        out["detection_source_precision"] = _all(cur, """
            select detection_source, count(*) as violations,
                   avg((violation_status = 'confirmed')::int) filter (where violation_status in ('confirmed', 'dismissed'))::numeric(5,4)
                     as confirmed_share_of_decided
            from governance.violations where violation_date >= %s group by 1 order by 3 desc""", (start,))
        out["models"] = active_models(cur)
        out["ai_agents"] = _all(cur, "select * from governance.v_hitl_summary order by reviews desc")
    else:
        raise ValueError(kind)
    out.setdefault("evidence", [f"report:{kind}:{d}"])
    return out


def active_models(cur) -> list[dict]:
    return _all(cur, """select model_name, model_version, algorithm, metrics, decision_threshold, training_batch,
                               sklearn_version, created_at
                        from governance.model_registry where is_active order by model_name""")


# ----------------------------------------------------------------------------- audit + human review
def review_priority(action: str, risk_category: str | None) -> str:
    if action in SEVERE_ACTIONS or risk_category == "critical":
        return "critical"
    if action in RESTRICTIVE_ACTIONS or risk_category == "high":
        return "high"
    return "normal"


def record_execution(cur, e: dict) -> dict:
    """Insert one agent execution, its findings and, when the recommendation is an enforcement action, a pending
    human review. The server decides whether review is needed; the model cannot opt out."""
    action = e["recommended_action"]
    requires_review = e["status"] == "success" and action not in NO_REVIEW_ACTIONS
    row = _one(cur, """insert into governance.ai_agent_executions
                         (n8n_execution_id, session_id, channel, intent, agent, input_text, input_sha256, seller_id,
                          model_id, tools_used, evidence, response_text, recommended_action, recommendation,
                          confidence, status, error_message, latency_ms, requires_review)
                       values (%(n8n_execution_id)s, %(session_id)s, %(channel)s, %(intent)s, %(agent)s, %(input_text)s,
                               %(input_sha256)s, %(seller_id)s, %(model_id)s, %(tools_used)s, %(evidence)s,
                               %(response_text)s, %(recommended_action)s, %(recommendation)s, %(confidence)s, %(status)s,
                               %(error_message)s, %(latency_ms)s, %(requires_review)s)
                       returning execution_id, created_at""", {**e, "requires_review": requires_review})
    for f in e["findings"]:
        cur.execute("""insert into governance.investigation_findings (execution_id, seller_id, finding_type, statement, evidence)
                       values (%s, %s, %s, %s, %s)""",
                    (row["execution_id"], e["seller_id"], f["finding_type"], f["statement"], f["evidence"]))
    review_id = None
    if requires_review:
        cat = _one(cur, "select rule_category from governance.risk_scores where seller_id = %s", (e["seller_id"],)) \
            if e["seller_id"] else None
        category = cat["rule_category"] if cat else None
        prio = review_priority(action, category)
        reason = f"AI recommended '{action}'. Enforcement actions always need a human decision."
        r = _one(cur, """insert into governance.human_review_decisions
                           (execution_id, seller_id, recommended_action, rationale, ai_confidence, risk_category,
                            review_priority, review_reason)
                         values (%s, %s, %s, %s, %s, %s, %s, %s) returning review_id""",
                 (row["execution_id"], e["seller_id"], action, e["rationale"], e["confidence"], category, prio, reason))
        review_id = r["review_id"]
    return {"execution_id": row["execution_id"], "created_at": row["created_at"], "requires_review": requires_review,
            "review_id": review_id}


def review_queue(cur, status: str, limit: int) -> list[dict]:
    return _all(cur, """select * from governance.v_review_queue where status = %s
                        order by array_position(array['critical','high','normal'], review_priority), created_at
                        limit %s""", (status, limit))


def decide_review(cur, review_id: int, decision: str, final_action: str | None, reviewer: str,
                  feedback: str | None) -> dict:
    """Record a human decision once. Returns {'state': 'ok'|'missing'|'decided', ...}."""
    cur_row = _one(cur, "select status, recommended_action from governance.human_review_decisions where review_id = %s",
                   (review_id,))
    if not cur_row:
        return {"state": "missing"}
    if cur_row["status"] != "pending":
        return {"state": "decided", "status": cur_row["status"]}
    recommended = cur_row["recommended_action"]
    final = {"approved": recommended, "rejected": final_action or "none", "modified": final_action}[decision]
    status = {"approved": "approved", "rejected": "rejected", "modified": "modified"}[decision]
    outcome = (f"Decision recorded: {status}, final action '{final}'. This system never executes enforcement; "
               "an authorized operator applies it in the source system (fictional simulation).")
    row = _one(cur, """update governance.human_review_decisions
                       set status = %s, reviewer = %s, final_action = %s, reviewer_feedback = %s,
                           is_override = %s, final_outcome = %s, decided_at = now()
                       where review_id = %s and status = 'pending'
                       returning review_id, status, final_action, is_override, decided_at, final_outcome""",
               (status, reviewer, final, feedback, final != recommended, outcome, review_id))
    if not row:  # decided by someone else between the read and the update
        return {"state": "decided"}
    return {"state": "ok", **row}

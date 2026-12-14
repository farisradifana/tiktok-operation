"""Fixed, parameterized SQL for every dashboard view. Read-only; run as gov_reader with search_path=governance.

No query text is built from user input. The filter fragments below are constants joined once at import time;
user choices reach the database only as bound parameters (%(name)s). Empty filters are passed as NULL,
which each fragment treats as "all".

Parameters (dashboard/filters.py): start/end (half-open current window), last (inclusive end date),
pstart/pend (previous window), ystart/yend (year-ago window), grain, seller, cats, vtypes, risk,
inv_status, teams. Drill-down queries add their own named keys.
"""
from __future__ import annotations

# ---- filter fragments ({a} = table alias) -------------------------------------------------------------------
_SELLER = "(%(seller)s::text is null or {a}.seller_id = %(seller)s)"
_RISK = ("(%(risk)s::text[] is null or {a}.seller_id in "
         "(select rs.seller_id from risk_scores rs where rs.rule_category = any(%(risk)s)))")
_CAT_VIA_PRODUCT = ("(%(cats)s::text[] is null or {a}.product_id in "
                    "(select pc.product_id from products pc where pc.product_category = any(%(cats)s)))")
_CAT = "(%(cats)s::text[] is null or {a}.product_category = any(%(cats)s))"
_VTYPE = "(%(vtypes)s::text[] is null or {a}.violation_type = any(%(vtypes)s))"
_TEAM_INV = "(%(teams)s::text[] is null or {a}.team = any(%(teams)s))"
_TEAM_OPS = "(%(teams)s::text[] is null or {a}.assigned_team = any(%(teams)s))"
_INV_STATUS = "(%(inv_status)s::text[] is null or {a}.investigation_status = any(%(inv_status)s))"


def _w(alias: str, *frags: str) -> str:
    return " and ".join(f.format(a=alias) for f in frags)


def _in(col: str, lo: str = "start", hi: str = "end") -> str:
    return f"{col} >= %({lo})s and {col} < %({hi})s"


CUR = _in  # current window helper, kept short for readability below

# Filtered violations: seller, risk category, product category, violation type.
FV = f"fv as (select v.* from violations v where {_w('v', _SELLER, _RISK, _CAT_VIA_PRODUCT, _VTYPE)})"
# Filtered enforcement: linked to a filtered violation, or (87 rows) unlinked when no violation-level filter is set.
FE = ("fe as (select e.* from enforcement e where e.violation_id in (select violation_id from fv) "
      "or (e.violation_id is null and %(vtypes)s::text[] is null and %(cats)s::text[] is null and "
      f"{_w('e', _SELLER, _RISK)}))")
# Filtered appeals: on a filtered enforcement.
FA = "fa as (select a.*, fe.enforcement_type, fe.enforcement_date from appeals a join fe using (enforcement_id))"
# Filtered investigations: on a filtered violation, plus team and investigation status.
FI = ("fi as (select i.*, g.team, v.violation_type, v.violation_severity, v.detection_source, v.seller_id "
      "from investigations i join fv v using (violation_id) left join investigators g using (investigator_id) "
      f"where {_w('g', _TEAM_INV)} and {_w('i', _INV_STATUS)})")
TXN_WHERE = _w("t", _SELLER, _RISK, _CAT_VIA_PRODUCT)
OPS_WHERE = _w("o", _TEAM_OPS)

# ---- filter options -----------------------------------------------------------------------------------------
OPTIONS = """
select (select as_of from analytics_settings limit 1) as as_of,
       (select etl_batch_id from analytics_settings limit 1) as etl_batch_id,
       (select min(violation_date)::date from violations) as data_start,
       (select array_agg(distinct product_category order by product_category) from products) as cats,
       (select array_agg(distinct violation_type order by violation_type) from violations) as vtypes,
       (select array_agg(distinct investigation_status order by investigation_status) from investigations) as inv_status,
       (select array_agg(t order by t) from (select team t from investigators union select assigned_team from operational_events) x) as teams
"""

# ---- shared ----------------------------------------------------------------------------------------------------
APPEAL_STATS = f"""
with {FV}, {FE}, {FA}
select count(*) filter (where {CUR('appeal_date')} and appeal_status = 'resolved') as resolved,
       count(*) filter (where {CUR('appeal_date')} and reviewer_decision in ('overturned', 'partially_overturned')) as reversed,
       count(*) filter (where {CUR('appeal_date', 'pstart', 'pend')} and appeal_status = 'resolved') as resolved_prev,
       count(*) filter (where {CUR('appeal_date', 'pstart', 'pend')} and reviewer_decision in ('overturned', 'partially_overturned')) as reversed_prev
from fa
"""

# ---- page 1: executive overview -----------------------------------------------------------------------------
OVERVIEW_KPIS = f"""
with {FV}, {FE}
select
  (select count(*) from sellers s where s.registration_date < %(end)s and {_w('s', _SELLER, _RISK)}) as sellers,
  (select count(*) from products p where p.listing_date < %(end)s and {_w('p', _SELLER, _RISK, _CAT)}) as products,
  (select count(*) from transactions t where {CUR('t.transaction_date')} and {TXN_WHERE}) as txn,
  (select count(*) from transactions t where {CUR('t.transaction_date', 'pstart', 'pend')} and {TXN_WHERE}) as txn_prev,
  (select count(*) from fv where {CUR('violation_date')}) as viol,
  (select count(*) from fv where {CUR('violation_date', 'pstart', 'pend')}) as viol_prev,
  (select count(*) from risk_scores r where r.rule_category in ('high', 'critical') and {_w('r', _SELLER, _RISK)}) as high_risk,
  (select count(*) from risk_scores r where r.review_priority = 'P1' and {_w('r', _SELLER, _RISK)}) as p1_sellers,
  (select count(*) from investigations i join fv using (violation_id)
     where i.investigation_status <> 'closed' and i.investigation_start < %(end)s) as open_inv,
  (select count(*) from investigations i join fv using (violation_id)
     where i.investigation_status <> 'closed' and i.investigation_start < %(last)s::date - 6) as aged_inv,
  (select count(*) from fv where violation_status = 'confirmed' and {CUR('violation_date')}) as confirmed,
  (select count(*) from fv where violation_status = 'confirmed' and {CUR('violation_date')}
     and exists (select 1 from enforcement e where e.violation_id = fv.violation_id)) as enforced,
  (select count(*) from fv where violation_status = 'confirmed' and {CUR('violation_date', 'pstart', 'pend')}) as confirmed_prev,
  (select count(*) from fv where violation_status = 'confirmed' and {CUR('violation_date', 'pstart', 'pend')}
     and exists (select 1 from enforcement e where e.violation_id = fv.violation_id)) as enforced_prev,
  (select count(*) from fe where {CUR('enforcement_date')}) as enf,
  (select count(*) from fe where {CUR('enforcement_date')}
     and exists (select 1 from appeals a where a.enforcement_id = fe.enforcement_id)) as appealed,
  (select count(*) from fe where {CUR('enforcement_date', 'pstart', 'pend')}) as enf_prev,
  (select count(*) from fe where {CUR('enforcement_date', 'pstart', 'pend')}
     and exists (select 1 from appeals a where a.enforcement_id = fe.enforcement_id)) as appealed_prev,
  (select count(*) from investigations i join fv using (violation_id)
     where {CUR('i.investigation_start')} and i.sla_status = 'met') as inv_met,
  (select count(*) from investigations i join fv using (violation_id)
     where {CUR('i.investigation_start')} and i.sla_status = 'breached') as inv_breached,
  (select count(*) from operational_events o where {CUR('o.event_timestamp')}) as ops_events,
  (select count(*) from operational_events o where {CUR('o.event_timestamp')} and o.error_type <> 'none') as ops_errors,
  (select count(*) from human_review_decisions h where h.status = 'pending' and {_w('h', _SELLER)}) as hitl_pending
"""

OVERVIEW_TREND = f"""
with {FV}, {FE},
a as (select date_trunc(%(grain)s, violation_date)::date as period,
             count(*) filter (where violation_status = 'confirmed') as confirmed,
             count(*) filter (where violation_status = 'dismissed') as dismissed,
             count(*) filter (where violation_status in ('open', 'under_review')) as pending
      from fv where {CUR('violation_date')} group by 1),
b as (select date_trunc(%(grain)s, enforcement_date)::date as period, count(*) as enforcements
      from fe where {CUR('enforcement_date')} group by 1)
select period, coalesce(confirmed, 0) as confirmed, coalesce(dismissed, 0) as dismissed,
       coalesce(pending, 0) as pending, coalesce(enforcements, 0) as enforcements
from a full join b using (period) order by period
"""

VIOLATIONS_BY_TYPE = f"""
with {FV}
select violation_type,
       count(*) filter (where {CUR('violation_date')}) as violations,
       count(*) filter (where {CUR('violation_date')} and violation_status = 'confirmed') as confirmed,
       count(*) filter (where {CUR('violation_date')} and violation_status = 'dismissed') as dismissed,
       count(*) filter (where {CUR('violation_date', 'pstart', 'pend')}) as violations_prev
from fv where violation_date >= %(pstart)s and violation_date < %(end)s
group by 1 order by violations desc
"""

RISK_DISTRIBUTION = f"""
select r.rule_category, r.review_priority, count(*) as sellers
from risk_scores r where {_w('r', _SELLER, _RISK)} group by 1, 2
"""

INVESTIGATION_STATUS = f"""
with {FV}, {FI}
select investigation_status, count(*) as investigations from fi where {CUR('investigation_start')} group by 1
"""

GEO = f"""
with {FV},
s as (select coalesce(s.country, 'Unknown') as country, s.seller_id, r.rule_category
      from sellers s left join risk_scores r using (seller_id) where {_w('s', _SELLER, _RISK)}),
tx as (select t.seller_id, count(*) as n from transactions t where {CUR('t.transaction_date')} and {TXN_WHERE} group by 1),
vi as (select seller_id, count(*) as n, count(*) filter (where violation_status = 'confirmed') as c
       from fv where {CUR('violation_date')} group by 1)
select s.country, count(*) as sellers,
       count(*) filter (where s.rule_category in ('high', 'critical')) as high_risk,
       coalesce(sum(tx.n), 0) as transactions, coalesce(sum(vi.n), 0) as violations, coalesce(sum(vi.c), 0) as confirmed
from s left join tx using (seller_id) left join vi using (seller_id)
group by 1 order by violations desc
"""

DRILL_COUNTRY_SELLERS = f"""
with {FV},
vi as (select seller_id, count(*) as violations from fv where {CUR('violation_date')} group by 1)
select r.seller_id, r.seller_name, r.rule_category, r.review_priority, r.rule_score, r.ml_probability,
       coalesce(vi.violations, 0) as violations
from v_seller_risk r left join vi using (seller_id)
where coalesce(r.country, 'Unknown') = %(country)s and {_w('r', _SELLER, _RISK)}
order by r.rule_score desc, vi.violations desc nulls last limit 50
"""

# ---- page 2: seller risk intelligence -----------------------------------------------------------------------
SELLER_SCORES = f"""
select r.seller_id, s.seller_category, coalesce(s.country, 'Unknown') as country, r.rule_score, r.rule_category,
       r.review_priority, r.ml_probability, r.ml_flag, r.is_anomaly, r.anomaly_score, r.top_driver
from risk_scores r join sellers s using (seller_id) where {_w('r', _SELLER, _RISK)}
"""

SELLER_RANKING = f"""
with {FV},
pv as (select seller_id, count(*) as period_violations from fv where {CUR('violation_date')} group by 1)
select r.seller_id, r.seller_name, coalesce(r.country, 'Unknown') as country, r.rule_category, r.review_priority,
       r.rule_score, r.ml_probability, r.is_anomaly, r.top_driver, coalesce(pv.period_violations, 0) as period_violations,
       r.confirmed_violation_count, r.enforcement_count, r.chargeback_rate, r.refund_rate, r.on_watchlist, r.seller_status
from v_seller_risk r left join pv using (seller_id)
where {_w('r', _SELLER, _RISK)}
order by r.rule_score desc, r.ml_probability desc nulls last limit 300
"""

REPEAT_OFFENDERS = f"""
with {FV},
c as (select seller_id, count(*) as n from fv where violation_status = 'confirmed' and violation_date < %(end)s group by 1)
select case when n = 1 then '1' when n = 2 then '2' when n <= 4 then '3-4' when n <= 9 then '5-9' else '10+' end as bucket,
       min(n) as ord, count(*) as sellers,
       count(*) filter (where exists (select 1 from enforcement e where e.seller_id = c.seller_id)) as enforced,
       count(*) filter (where s.seller_status in ('banned', 'suspended')) as restricted
from c join sellers s using (seller_id) group by 1 order by ord
"""

TXN_TREND = f"""
select date_trunc(%(grain)s, t.transaction_date)::date as period, count(*) as transactions,
       avg((t.refund_status = 'refunded')::int)::float as refund_rate,
       avg((t.payment_status = 'chargeback')::int)::float as chargeback_rate,
       avg((t.payment_status = 'failed')::int)::float as failed_rate
from transactions t where {CUR('t.transaction_date')} and {TXN_WHERE}
group by 1 order by 1
"""

ACTIVE_MODELS = """
select model_name, model_version, algorithm, decision_threshold, metrics, features, registered_at
from model_registry where is_active order by model_name
"""

SELLER_PROFILE = "select * from v_seller_risk where seller_id = %(sid)s"

SELLER_VIOLATION_HISTORY = """
select date_trunc('month', violation_date)::date as period, violation_type, violation_status, count(*) as n
from violations where seller_id = %(sid)s group by 1, 2, 3 order by 1
"""

SELLER_RECORDS = """
select * from (
  select violation_date as ts, 'Violation' as kind, violation_id as ref,
         violation_type || ' / ' || violation_severity as detail, violation_status as status
  from violations where seller_id = %(sid)s
  union all
  select i.investigation_start, 'Investigation', i.investigation_id, coalesce(i.investigation_result, '-'), i.investigation_status
  from investigations i join violations v using (violation_id) where v.seller_id = %(sid)s
  union all
  select enforcement_date, 'Enforcement', enforcement_id, enforcement_type, enforcement_status
  from enforcement where seller_id = %(sid)s
  union all
  select appeal_date, 'Appeal', appeal_id, appeal_reason, coalesce(reviewer_decision, appeal_status)
  from appeals where seller_id = %(sid)s
) x order by ts desc nulls last limit 60
"""

SELLER_TXN = """
select date_trunc('month', transaction_date)::date as period, count(*) as transactions,
       avg((refund_status = 'refunded')::int)::float as refund_rate,
       avg((payment_status = 'chargeback')::int)::float as chargeback_rate
from transactions where seller_id = %(sid)s group by 1 order by 1
"""

# ---- page 3: product compliance -----------------------------------------------------------------------------
PRODUCT_CATEGORY = f"""
with {FV},
p as (select product_category, count(*) as listings,
             count(*) filter (where policy_risk_category in ('high', 'restricted')) as high_risk_listings,
             count(*) filter (where listing_status in ('removed', 'delisted')) as removed
      from products p where p.listing_date < %(end)s and {_w('p', _SELLER, _RISK, _CAT)} group by 1),
v as (select pr.product_category, count(*) as violations,
             count(*) filter (where fv.violation_status = 'confirmed') as confirmed
      from fv join products pr on pr.product_id = fv.product_id where {CUR('fv.violation_date')} group by 1)
select product_category, listings, high_risk_listings, removed,
       coalesce(violations, 0) as violations, coalesce(confirmed, 0) as confirmed
from p left join v using (product_category) order by violations desc
"""

LISTING_TREND = f"""
select date_trunc(%(grain)s, p.listing_date)::date as period, p.listing_status, count(*) as listings
from products p where {CUR('p.listing_date')} and {_w('p', _SELLER, _RISK, _CAT)}
group by 1, 2 order by 1
"""

TYPE_BY_CATEGORY = f"""
with {FV}
select pr.product_category, fv.violation_type, count(*) as violations,
       count(*) filter (where fv.violation_status = 'confirmed') as confirmed
from fv join products pr on pr.product_id = fv.product_id where {CUR('fv.violation_date')}
group by 1, 2
"""

MODERATION_OUTCOMES = f"""
with {FV}, {FE}
select pr.product_category, fe.enforcement_type, count(*) as actions
from fe join violations v on v.violation_id = fe.violation_id join products pr on pr.product_id = v.product_id
where {CUR('fe.enforcement_date')} group by 1, 2
"""

APPEAL_TREND = f"""
with {FV}, {FE}, {FA}
select date_trunc(%(grain)s, appeal_date)::date as period, count(*) as appeals,
       count(*) filter (where reviewer_decision = 'overturned') as overturned,
       count(*) filter (where reviewer_decision = 'partially_overturned') as partial,
       count(*) filter (where reviewer_decision = 'upheld') as upheld,
       count(*) filter (where appeal_status <> 'resolved') as pending
from fa where {CUR('appeal_date')} group by 1 order by 1
"""

DRILL_CATEGORY_PRODUCTS = f"""
with {FV}
select pr.product_id, pr.product_name, pr.seller_id, pr.listing_status, pr.policy_risk_category,
       count(*) as violations, count(*) filter (where fv.violation_status = 'confirmed') as confirmed,
       string_agg(distinct fv.violation_type, ', ') as types
from fv join products pr on pr.product_id = fv.product_id
where {CUR('fv.violation_date')} and pr.product_category = %(category)s
group by 1, 2, 3, 4, 5 order by violations desc, confirmed desc limit 50
"""

# ---- page 4: investigation performance ----------------------------------------------------------------------
INVESTIGATION_KPIS = f"""
with {FV}, {FI}
select count(*) filter (where {CUR('investigation_start')}) as started,
       count(*) filter (where {CUR('investigation_start', 'pstart', 'pend')}) as started_prev,
       avg(processing_time_hours) filter (where investigation_status = 'closed' and {CUR('investigation_end')}) as avg_hours,
       avg(processing_time_hours) filter (where investigation_status = 'closed' and {CUR('investigation_end', 'pstart', 'pend')}) as avg_hours_prev,
       count(*) filter (where investigation_status <> 'closed' and investigation_start < %(end)s) as backlog,
       count(*) filter (where sla_status = 'met' and {CUR('investigation_start')}) as met,
       count(*) filter (where sla_status = 'breached' and {CUR('investigation_start')}) as breached,
       count(*) filter (where sla_status = 'met' and {CUR('investigation_start', 'pstart', 'pend')}) as met_prev,
       count(*) filter (where sla_status = 'breached' and {CUR('investigation_start', 'pstart', 'pend')}) as breached_prev,
       count(*) filter (where investigation_status = 'closed' and {CUR('investigation_start')}) as closed,
       count(*) filter (where investigation_status = 'closed' and {CUR('investigation_start', 'pstart', 'pend')}) as closed_prev
from fi
"""

INVESTIGATION_TREND = f"""
with {FV}, {FI}
select date_trunc(%(grain)s, investigation_start)::date as period, count(*) as started,
       count(*) filter (where investigation_status = 'closed') as closed,
       avg(processing_time_hours) filter (where investigation_status = 'closed') as avg_hours,
       count(*) filter (where sla_status = 'met') as met, count(*) filter (where sla_status = 'breached') as breached
from fi where {CUR('investigation_start')} group by 1 order by 1
"""

INVESTIGATION_OUTCOMES = f"""
with {FV}, {FI}
select coalesce(investigation_result, 'pending') as result, count(*) as investigations
from fi where {CUR('investigation_start')} group by 1 order by 2 desc
"""

INVESTIGATORS = f"""
with {FV}, {FI}
select investigator_id, coalesce(team, 'Unassigned') as team, count(*) as cases,
       count(*) filter (where investigation_status = 'closed') as closed,
       avg(processing_time_hours) filter (where investigation_status = 'closed') as avg_hours,
       count(*) filter (where sla_status = 'met') as met, count(*) filter (where sla_status = 'breached') as breached,
       count(*) filter (where investigation_result = 'violation_confirmed') as confirmed,
       count(*) filter (where investigation_status <> 'closed') as open
from fi where {CUR('investigation_start')} group by 1, 2 order by cases desc
"""

OPEN_CASES = f"""
with {FV}, {FI}
select investigation_id, violation_id, seller_id, investigation_status, violation_type, violation_severity,
       coalesce(team, 'Unassigned') as team, investigator_id, investigation_start::date as started,
       (%(last)s::date - investigation_start::date) as age_days
from fi where investigation_status <> 'closed' and investigation_start < %(end)s
order by age_days desc
"""

SEVERITY_BOTTLENECK = f"""
with {FV}, {FI}
select f.violation_severity as severity, t.target_hours, count(*) as cases,
       avg(f.processing_time_hours) filter (where f.investigation_status = 'closed') as avg_hours,
       percentile_cont(0.9) within group (order by f.processing_time_hours)
         filter (where f.investigation_status = 'closed') as p90_hours,
       count(*) filter (where f.sla_status = 'met') as met, count(*) filter (where f.sla_status = 'breached') as breached
from fi f left join ref_sla_target t on t.severity = f.violation_severity
where {CUR('f.investigation_start')} group by 1, 2 order by t.target_hours
"""

DRILL_INVESTIGATOR_CASES = f"""
with {FV}, {FI}
select investigation_id, violation_id, seller_id, violation_type, violation_severity, investigation_status,
       investigation_result, sla_status, round(processing_time_hours::numeric, 1)::float as hours,
       investigation_start::date as started
from fi where {CUR('investigation_start')} and investigator_id = %(investigator)s
order by investigation_start desc limit 200
"""

# ---- page 5: operational efficiency -------------------------------------------------------------------------
OPS_KPIS = f"""
select count(*) filter (where {CUR('event_timestamp')}) as events,
       count(*) filter (where {CUR('event_timestamp', 'pstart', 'pend')}) as events_prev,
       avg(processing_time) filter (where {CUR('event_timestamp')}) as avg_min,
       avg(processing_time) filter (where {CUR('event_timestamp', 'pstart', 'pend')}) as avg_min_prev,
       count(*) filter (where {CUR('event_timestamp')} and sla_status = 'met') as met,
       count(*) filter (where {CUR('event_timestamp', 'pstart', 'pend')} and sla_status = 'met') as met_prev,
       count(*) filter (where {CUR('event_timestamp')} and error_type <> 'none') as errors,
       count(*) filter (where {CUR('event_timestamp', 'pstart', 'pend')} and error_type <> 'none') as errors_prev,
       count(*) filter (where {CUR('event_timestamp')} and automation_status = 'manual') as manual,
       count(*) filter (where {CUR('event_timestamp', 'pstart', 'pend')} and automation_status = 'manual') as manual_prev,
       count(*) filter (where {CUR('event_timestamp')} and sla_status = 'met' and error_type = 'none') as clean,
       count(*) filter (where {CUR('event_timestamp', 'pstart', 'pend')} and sla_status = 'met' and error_type = 'none') as clean_prev
from operational_events o where o.event_timestamp >= %(pstart)s and o.event_timestamp < %(end)s and {OPS_WHERE}
"""

OPS_BACKLOG = f"""
with {FV}, {FE}, {FA}
select * from (values
  ('Violations awaiting triage', (select count(*) from fv where violation_status in ('open', 'under_review') and violation_date < %(end)s)),
  ('Listings pending review', (select count(*) from products p where p.listing_status = 'pending_review'
                                and p.listing_date < %(end)s and {_w('p', _SELLER, _RISK, _CAT)})),
  ('Open investigations', (select count(*) from investigations i join fv using (violation_id)
                           where i.investigation_status <> 'closed' and i.investigation_start < %(end)s)),
  ('Appeals pending', (select count(*) from fa where appeal_status <> 'resolved' and appeal_date < %(end)s)),
  ('AI recommendations pending review', (select count(*) from human_review_decisions h
                                          where h.status = 'pending' and {_w('h', _SELLER)}))
) q(queue, items)
"""

OPS_BY_TEAM = f"""
select assigned_team as team, count(*) as events, avg(processing_time) as avg_min,
       percentile_cont(0.9) within group (order by processing_time) as p90_min,
       avg((sla_status = 'breached')::int)::float as breach_rate, avg((error_type <> 'none')::int)::float as error_rate,
       avg((automation_status = 'manual')::int)::float as manual_share
from operational_events o where {CUR('o.event_timestamp')} and {OPS_WHERE} group by 1 order by events desc
"""

OPS_BY_PROCESS = f"""
select process_name as process, count(*) as events, avg(processing_time) as avg_min,
       percentile_cont(array[0.1, 0.25, 0.5, 0.75, 0.9]) within group (order by processing_time) as q,
       avg((sla_status = 'breached')::int)::float as breach_rate, avg((error_type <> 'none')::int)::float as error_rate,
       avg((automation_status = 'manual')::int)::float as manual_share
from operational_events o where {CUR('o.event_timestamp')} and {OPS_WHERE} group by 1 order by avg_min desc
"""

OPS_ERROR_TREND = f"""
select date_trunc(%(grain)s, event_timestamp)::date as period, error_type, count(*) as events
from operational_events o where {CUR('o.event_timestamp')} and {OPS_WHERE} group by 1, 2 order by 1
"""

OPS_BY_AUTOMATION = f"""
select automation_status, count(*) as events, avg(processing_time) as avg_min,
       avg((sla_status = 'breached')::int)::float as breach_rate, avg((error_type <> 'none')::int)::float as error_rate
from operational_events o where {CUR('o.event_timestamp')} and {OPS_WHERE} group by 1
"""

DRILL_ERROR_EVENTS = f"""
select event_id, event_timestamp, process_name, assigned_team, automation_status, sla_status,
       round(processing_time::numeric, 1)::float as minutes
from operational_events o where {CUR('o.event_timestamp')} and {OPS_WHERE} and o.error_type = %(error_type)s
order by event_timestamp desc limit 200
"""

# ---- page 6: AI automation performance ----------------------------------------------------------------------
AI_KPIS = f"""
with {FV}
select
  (select count(*) from operational_events o where {CUR('o.event_timestamp')} and {OPS_WHERE}) as ops_events,
  (select count(*) from operational_events o where {CUR('o.event_timestamp')} and {OPS_WHERE}
     and o.automation_status <> 'manual') as ops_automated,
  (select count(*) from operational_events o where {CUR('o.event_timestamp', 'pstart', 'pend')} and {OPS_WHERE}) as ops_events_prev,
  (select count(*) from operational_events o where {CUR('o.event_timestamp', 'pstart', 'pend')} and {OPS_WHERE}
     and o.automation_status <> 'manual') as ops_automated_prev,
  (select count(*) from operational_events o where {CUR('o.event_timestamp')} and {OPS_WHERE}
     and o.automation_status = 'manual') as ops_manual,
  (select count(*) from operational_events o where {CUR('o.event_timestamp', 'ystart', 'yend')} and {OPS_WHERE}) as ops_events_yoy,
  (select count(*) from operational_events o where {CUR('o.event_timestamp', 'ystart', 'yend')} and {OPS_WHERE}
     and o.automation_status = 'manual') as ops_manual_yoy,
  (select count(*) from fv where detection_source = 'ml_model' and violation_status = 'confirmed' and {CUR('violation_date')}) as ml_confirmed,
  (select count(*) from fv where detection_source = 'ml_model' and violation_status = 'dismissed' and {CUR('violation_date')}) as ml_dismissed,
  (select count(*) from fv where detection_source = 'ml_model' and violation_status = 'confirmed' and {CUR('violation_date', 'pstart', 'pend')}) as ml_confirmed_prev,
  (select count(*) from fv where detection_source = 'ml_model' and violation_status = 'dismissed' and {CUR('violation_date', 'pstart', 'pend')}) as ml_dismissed_prev,
  (select count(*) from human_review_decisions h where h.status <> 'pending' and {CUR('h.decided_at')} and {_w('h', _SELLER)}) as decided,
  (select count(*) from human_review_decisions h where h.is_override and {CUR('h.decided_at')} and {_w('h', _SELLER)}) as overrides,
  (select count(*) from ai_agent_executions x where {CUR('x.created_at')} and {_w('x', _SELLER)}) as runs,
  (select count(*) from ai_agent_executions x where x.status = 'success' and {CUR('x.created_at')} and {_w('x', _SELLER)}) as runs_ok,
  (select avg(x.latency_ms) from ai_agent_executions x where {CUR('x.created_at')} and {_w('x', _SELLER)}) as avg_latency_ms
"""

AGENT_TREND = f"""
select date_trunc(%(grain)s, created_at)::date as period, agent, status, count(*) as runs, avg(latency_ms) as avg_latency_ms,
       count(*) filter (where requires_review) as sent_to_review
from ai_agent_executions x where {CUR('x.created_at')} and {_w('x', _SELLER)} group by 1, 2, 3 order by 1
"""

HITL_TREND = f"""
select date_trunc(%(grain)s, created_at)::date as period, status, count(*) as reviews,
       count(*) filter (where is_override) as overrides
from human_review_decisions h where {CUR('h.created_at')} and {_w('h', _SELLER)} group by 1, 2 order by 1
"""

DETECTION_SOURCE = f"""
with {FV}
select fv.detection_source, count(*) as violations,
       count(*) filter (where fv.violation_status = 'confirmed') as confirmed,
       count(*) filter (where fv.violation_status = 'dismissed') as dismissed,
       avg(i.processing_time_hours) filter (where i.investigation_status = 'closed') as avg_hours
from fv left join investigations i using (violation_id) where {CUR('fv.violation_date')}
group by 1 order by violations desc
"""

AUTOMATION_BY_PROCESS = f"""
select process_name as process, count(*) as events,
       count(*) filter (where automation_status = 'manual') as manual,
       count(*) filter (where automation_status <> 'manual') as automated,
       avg(processing_time) filter (where automation_status = 'manual') as manual_min,
       avg(processing_time) filter (where automation_status = 'automated') as auto_min,
       avg((error_type <> 'none')::int) filter (where automation_status = 'manual')::float as manual_error_rate,
       avg((error_type <> 'none')::int) filter (where automation_status = 'automated')::float as auto_error_rate
from operational_events o where {CUR('o.event_timestamp')} and {OPS_WHERE} group by 1 order by manual desc
"""

# ---- data architecture --------------------------------------------------------------------------------------
TAXONOMY_VIOLATIONS = f"""
with {FV}
select violation_type, violation_severity, count(*) as violations from fv where {CUR('violation_date')} group by 1, 2
"""

TAXONOMY_PRODUCTS = f"""
select product_category, policy_risk_category, count(*) as listings
from products p where p.listing_date < %(end)s and {_w('p', _SELLER, _RISK, _CAT)} group by 1, 2
"""

ONTOLOGY_RULES = """
select * from (values
  ('appeal_after_enforcement', (select count(*) from appeals a join enforcement e using (enforcement_id) where a.appeal_date < e.enforcement_date)),
  ('investigation_end_after_start', (select count(*) from investigations where investigation_end < investigation_start)),
  ('enforcement_after_violation', (select count(*) from enforcement e join violations v using (violation_id) where e.enforcement_date < v.violation_date)),
  ('enforcement_has_violation', (select count(*) from enforcement where violation_id is null)),
  ('product_belongs_to_seller', (select count(*) from products p where not exists (select 1 from sellers s where s.seller_id = p.seller_id))),
  ('confirmed_has_investigation', (select count(*) from violations v where v.violation_status = 'confirmed'
                                   and not exists (select 1 from investigations i where i.violation_id = v.violation_id)))
) r(rule, violations)
"""

KNOWLEDGE_GRAPH = """
select v.violation_id, v.violation_type, v.violation_severity, v.violation_status, v.violation_date,
       p.product_id, p.product_category, i.investigation_id, i.investigation_result,
       e.enforcement_id, e.enforcement_type, a.appeal_id, a.reviewer_decision
from violations v left join products p using (product_id)
left join investigations i using (violation_id)
left join enforcement e on e.violation_id = v.violation_id
left join appeals a on a.enforcement_id = e.enforcement_id
where v.seller_id = %(sid)s order by v.violation_date desc limit 12
"""

TABLE_COLUMNS = """
select c.table_name, c.column_name, c.data_type, c.is_nullable, c.ordinal_position
from information_schema.columns c where c.table_schema = 'governance' order by c.table_name, c.ordinal_position
"""

TABLE_ROWS = """
select c.relname as table_name, c.reltuples::bigint as approx_rows,
       case c.relkind when 'v' then 'view' else 'table' end as kind
from pg_class c join pg_namespace n on n.oid = c.relnamespace
where n.nspname = 'governance' and c.relkind in ('r', 'v') order by 1
"""

ETL_FILES = """
select etl_batch_id, file, detected_format, condition, role, handler, entities, status, rows_extracted, rows_good,
       rows_rejected, rows_duplicate, format_mismatch
from etl_file_log where etl_batch_id = (select etl_batch_id from analytics_settings limit 1) order by file
"""

ETL_LOADS = """
select etl_batch_id, mode, status, table_counts, started_at, finished_at
from etl_load_log order by finished_at desc nulls last limit 5
"""

DQ_FLAGS = """
select tbl, dq_flags, count(*) as rows from (
  select 'sellers' as tbl, dq_flags from sellers union all
  select 'products', dq_flags from products union all
  select 'transactions', dq_flags from transactions union all
  select 'violations', dq_flags from violations union all
  select 'investigations', dq_flags from investigations union all
  select 'investigators', dq_flags from investigators union all
  select 'enforcement', dq_flags from enforcement union all
  select 'appeals', dq_flags from appeals union all
  select 'operational_events', dq_flags from operational_events union all
  select 'seller_kyc_checks', dq_flags from seller_kyc_checks union all
  select 'seller_notes', dq_flags from seller_notes union all
  select 'seller_watchlist', dq_flags from seller_watchlist
) x where dq_flags is not null group by 1, 2 order by 3 desc
"""

# ---- human review page ------------------------------------------------------------------------------------------
AGENT_RECENT = """
select e.created_at, e.agent, e.intent, e.channel, e.seller_id, e.status, e.recommended_action, e.confidence,
       e.requires_review, e.latency_ms, jsonb_array_length(coalesce(e.evidence, '[]'::jsonb)) as evidence_items,
       left(e.input_text, 160) as question, left(e.response_text, 300) as answer, h.review_id, h.status as review_status
from ai_agent_executions e
left join human_review_decisions h using (execution_id)
order by e.created_at desc
limit 100
"""

# ---- ask the agents page ----------------------------------------------------------------------------------------
AGENT_RUN = """
select e.agent, e.intent, e.status, e.seller_id, e.recommended_action, e.confidence, e.latency_ms, e.tools_used,
       e.evidence, e.recommendation ->> 'rationale' as rationale,
       (select count(*) from investigation_findings f where f.execution_id = e.execution_id) as findings
from ai_agent_executions e
where e.execution_id = %(execution_id)s
"""


QUERIES: dict[str, str] = {k: v for k, v in globals().items() if k.isupper() and isinstance(v, str)
                           and not k.startswith("_")
                           and k not in ("FV", "FE", "FA", "FI", "TXN_WHERE", "OPS_WHERE")}

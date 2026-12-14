-- 0002_risk_scoring.sql
-- FICTIONAL portfolio simulation. Risk scores, ML predictions, model registry and SQL seller features.
-- Only adds objects in schema governance. Written by: .\scripts\risk.cmd publish

create table governance.analytics_settings (
  id           boolean primary key default true check (id),   -- single row
  as_of        date not null,
  etl_batch_id text not null,
  updated_at   timestamptz not null default now()
);

create table governance.model_registry (
  model_version      text primary key,
  model_name         text not null,
  algorithm          text not null,
  params             jsonb not null,
  features           jsonb not null,
  metrics            jsonb not null,
  decision_threshold numeric(6,4),
  training_batch     text not null,
  sklearn_version    text not null,
  artifact_sha256    text not null,
  created_at         timestamptz not null,
  registered_at      timestamptz not null default now(),
  is_active          boolean not null default false
);
create unique index model_registry_one_active on governance.model_registry (model_name) where is_active;

create table governance.risk_scores (
  seller_id                  text primary key references governance.sellers,
  as_of                      date not null,
  etl_batch_id               text not null,
  rule_score                 numeric(5,2) not null check (rule_score between 0 and 100),
  rule_category              text not null check (rule_category in ('low','medium','high','critical')),
  comp_violation_frequency   numeric(5,4) not null,
  comp_violation_severity    numeric(5,4) not null,
  comp_transaction_anomaly   numeric(5,4) not null,
  comp_repeat_violation      numeric(5,4) not null,
  comp_investigation_history numeric(5,4) not null,
  top_driver                 text,
  anomaly_score              numeric(5,4) not null check (anomaly_score between 0 and 1),
  is_anomaly                 boolean not null,
  ml_probability             numeric(5,4) not null check (ml_probability between 0 and 1),
  ml_flag                    boolean not null,
  review_priority            text not null check (review_priority in ('P1','P2','P3','P4')),
  split                      text not null check (split in ('train','validation','test')),
  if_model_version           text not null references governance.model_registry,
  rf_model_version           text not null references governance.model_registry,
  scored_at                  timestamptz not null default now()
);
create index on governance.risk_scores (rule_category);
create index on governance.risk_scores (review_priority);

create table governance.ml_predictions (
  model_version text not null references governance.model_registry,
  seller_id     text not null references governance.sellers,
  model_name    text not null,
  score         numeric(5,4) not null,
  flag          boolean not null,
  split         text not null check (split in ('train','validation','test')),
  predicted_at  timestamptz not null default now(),
  primary key (model_version, seller_id)
);

-- SQL definition of the core seller features. Must match src/risk/features.py (checked on every publish).
create materialized view governance.mv_seller_features as
with s as (select as_of, ((as_of + 1)::timestamp at time zone 'UTC') as end_ts from governance.analytics_settings),
txn as (
  select t.seller_id, count(*) as txn_count, sum(t.order_value)::double precision as gmv,
         avg(coalesce(t.refund_status = 'refunded', false)::int)::double precision as refund_rate,
         avg(coalesce(t.payment_status = 'chargeback', false)::int)::double precision as chargeback_rate
  from governance.transactions t, s where t.transaction_date < s.end_ts group by 1),
vio as (
  select v.seller_id, count(*) as violations_total,
         count(*) filter (where v.violation_date >= s.end_ts - interval '365 days') as violations_365d,
         count(*) filter (where v.violation_date >= s.end_ts - interval '365 days' and v.violation_status = 'confirmed') as confirmed_365d,
         coalesce(sum(case v.violation_severity when 'low' then 1 when 'medium' then 2 when 'high' then 3 when 'critical' then 4 end)
                  filter (where v.violation_date >= s.end_ts - interval '365 days'), 0) as severity_points_365d
  from governance.violations v, s where v.violation_date < s.end_ts group by 1),
enf as (select e.seller_id, count(*) as enforcement_count from governance.enforcement e, s where e.enforcement_date < s.end_ts group by 1),
inv as (
  select v.seller_id, count(*) filter (where i.investigation_result = 'violation_confirmed') as confirmed_investigations
  from governance.investigations i join governance.violations v using (violation_id), s
  where i.investigation_start < s.end_ts group by 1),
prd as (select seller_id, count(*) as product_count from governance.products group by 1)
select se.seller_id, (select as_of from s) as as_of,
       coalesce(txn.txn_count, 0) as txn_count, coalesce(txn.gmv, 0) as gmv,
       coalesce(txn.refund_rate, 0) as refund_rate, coalesce(txn.chargeback_rate, 0) as chargeback_rate,
       coalesce(vio.violations_total, 0) as violations_total, coalesce(vio.violations_365d, 0) as violations_365d,
       coalesce(vio.confirmed_365d, 0) as confirmed_365d, coalesce(vio.severity_points_365d, 0) as severity_points_365d,
       coalesce(enf.enforcement_count, 0) as enforcement_count,
       coalesce(inv.confirmed_investigations, 0) as confirmed_investigations,
       coalesce(prd.product_count, 0) as product_count
from governance.sellers se
left join txn using (seller_id) left join vio using (seller_id) left join enf using (seller_id)
left join inv using (seller_id) left join prd using (seller_id)
with no data;
create unique index on governance.mv_seller_features (seller_id);

create view governance.v_seller_risk with (security_invoker = true) as
select o.*, r.rule_score, r.rule_category, r.top_driver,
       r.comp_violation_frequency, r.comp_violation_severity, r.comp_transaction_anomaly,
       r.comp_repeat_violation, r.comp_investigation_history,
       r.anomaly_score, r.is_anomaly, r.ml_probability, r.ml_flag, r.review_priority,
       r.if_model_version, r.rf_model_version, r.as_of as scored_as_of
from governance.v_seller_overview o join governance.risk_scores r using (seller_id);

create view governance.v_risk_summary with (security_invoker = true) as
select rule_category, review_priority, count(*) as sellers,
       avg(rule_score)::numeric(6,2) as avg_rule_score,
       avg(ml_probability)::numeric(6,4) as avg_ml_probability,
       count(*) filter (where is_anomaly) as anomalies,
       count(*) filter (where ml_flag) as ml_flagged
from governance.risk_scores group by 1, 2;

-- access: same model as 0001 (RLS default deny, read policy for gov_reader only)
do $$
declare t text;
begin
  foreach t in array array['analytics_settings', 'model_registry', 'risk_scores', 'ml_predictions'] loop
    execute format('alter table governance.%I enable row level security', t);
    execute format('create policy gov_reader_select on governance.%I for select to gov_reader using (true)', t);
    execute format('grant select on governance.%I to gov_reader', t);
  end loop;
end $$;
grant select on governance.mv_seller_features, governance.v_seller_risk, governance.v_risk_summary to gov_reader;

-- 0001_governance_schema.sql
-- TikTok Shop Governance Intelligence - FICTIONAL portfolio simulation, synthetic data only.
-- Creates the project schemas, tables, constraints, indexes, read-only role, RLS and base views.
-- Touches nothing outside schemas "governance" and "governance_ml" except creating role "gov_reader".
-- Applied by: .\scripts\db.cmd migrate --apply   (runs in one transaction; recorded in governance.schema_migrations)

create schema governance;
create schema governance_ml;   -- ground-truth labels for model evaluation; no read grant for gov_reader
comment on schema governance is 'Fictional portfolio simulation (synthetic data). Not TikTok data or policy.';
comment on schema governance_ml is 'Hold-out ground truth for ML evaluation only. Never used as model features.';

revoke all on schema governance, governance_ml from public;
do $$ begin
  if exists (select 1 from pg_roles where rolname = 'anon') then
    execute 'revoke all on schema governance, governance_ml from anon, authenticated';
  end if;
end $$;

create table governance.schema_migrations (
  version     text primary key,
  applied_at  timestamptz not null default now(),
  applied_by  text not null default current_user,
  checksum    text not null
);

-- --------------------------------------------------------------------------------------------- reference
create table governance.ref_violation_type (
  code          text primary key check (code in ('counterfeit','prohibited_item','misleading_description','price_manipulation',
                  'fake_reviews','transaction_fraud','ip_infringement','unsafe_product','restricted_category','off_platform_transaction')),
  policy_ref    text not null,
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);

create table governance.ref_sla_target (
  severity      text primary key check (severity in ('low','medium','high','critical')),
  target_hours  integer not null check (target_hours > 0),
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);

create table governance.investigators (
  investigator_id text primary key check (investigator_id ~ '^R\d{3}$'),
  team            text not null,
  hire_wave       integer,
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);

-- --------------------------------------------------------------------------------------------- core entities
create table governance.sellers (
  seller_id           text primary key check (seller_id ~ '^S\d{5}$'),
  seller_name         text not null,
  registration_date   timestamptz not null,
  seller_location     text,
  country             text,
  seller_category     text not null,
  seller_status       text not null check (seller_status in ('active','inactive','suspended','banned','under_review')),
  verification_status text check (verification_status in ('verified','pending','unverified','rejected')),
  account_age_days    integer check (account_age_days >= 0),
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);

create table governance.products (
  product_id           text primary key check (product_id ~ '^P\d{6}$'),
  seller_id            text not null references governance.sellers,
  product_name         text not null,
  product_category     text not null,
  product_description  text,
  listing_status       text not null check (listing_status in ('active','removed','pending_review','delisted')),
  product_price        numeric(12,2) check (product_price > 0),
  listing_date         timestamptz not null,
  policy_risk_category text not null check (policy_risk_category in ('low','medium','high','restricted')),
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);
create index on governance.products (seller_id);
create index on governance.products (product_category);

create table governance.transactions (
  transaction_id        text primary key check (transaction_id ~ '^T\d{7}$'),
  seller_id             text not null references governance.sellers,
  product_id            text not null references governance.products,
  transaction_date      timestamptz not null,
  order_value           numeric(12,2) not null check (order_value > 0),
  payment_status        text check (payment_status in ('paid','chargeback','failed','pending')),
  refund_status         text not null check (refund_status in ('none','requested','refunded','rejected')),
  transaction_frequency integer check (transaction_frequency >= 0),
  customer_rating       numeric(3,1) check (customer_rating between 1 and 5),
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);
create index on governance.transactions (seller_id, transaction_date);
create index on governance.transactions (product_id);
create index on governance.transactions (transaction_date);

create table governance.violations (
  violation_id       text primary key check (violation_id ~ '^V\d{6}$'),
  seller_id          text not null references governance.sellers,
  product_id         text references governance.products,
  violation_type     text not null references governance.ref_violation_type (code),
  violation_severity text not null check (violation_severity in ('low','medium','high','critical')),
  detection_source   text not null check (detection_source in ('ml_model','rule_engine','user_report','manual_review','brand_report')),
  violation_date     timestamptz not null,
  violation_status   text not null check (violation_status in ('open','under_review','confirmed','dismissed')),
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);
create index on governance.violations (seller_id, violation_date);
create index on governance.violations (product_id);
create index on governance.violations (violation_date);

create table governance.investigations (
  investigation_id      text primary key check (investigation_id ~ '^INV\d{6}$'),
  violation_id          text not null references governance.violations,
  investigator_id       text,   -- no FK on purpose: unknown investigator IDs are kept and flagged (dq_flags)
  investigation_start   timestamptz not null,
  investigation_end     timestamptz,
  investigation_status  text not null check (investigation_status in ('open','in_progress','closed','escalated')),
  investigation_result  text check (investigation_result in ('violation_confirmed','no_violation','insufficient_evidence','escalated')),
  processing_time_hours numeric(10,2) check (processing_time_hours >= 0),
  sla_status            text not null check (sla_status in ('met','breached','pending')),
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);
create index on governance.investigations (violation_id);
create index on governance.investigations (investigator_id);
create index on governance.investigations (investigation_start);

create table governance.enforcement (
  enforcement_id     text primary key check (enforcement_id ~ '^ENF\d{6}$'),
  seller_id          text not null references governance.sellers,
  violation_id       text references governance.violations,
  enforcement_type   text not null check (enforcement_type in ('warning','listing_removal','product_restriction','fund_hold',
                       'temporary_suspension','permanent_ban')),
  enforcement_date   timestamptz not null,
  enforcement_status text not null check (enforcement_status in ('active','completed','reversed')),
  enforcement_reason text,
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);
create index on governance.enforcement (seller_id, enforcement_date);
create index on governance.enforcement (violation_id);

create table governance.appeals (
  appeal_id         text primary key check (appeal_id ~ '^APL\d{5}$'),
  seller_id         text not null references governance.sellers,
  enforcement_id    text not null references governance.enforcement,
  appeal_date       timestamptz not null,
  appeal_reason     text,
  appeal_status     text not null check (appeal_status in ('pending','under_review','resolved')),
  reviewer_decision text check (reviewer_decision in ('upheld','overturned','partially_overturned')),
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);
create index on governance.appeals (seller_id);
create index on governance.appeals (enforcement_id);

create table governance.operational_events (
  event_id          text primary key check (event_id ~ '^E\d{7}$'),
  event_timestamp   timestamptz not null,
  process_name      text not null check (process_name in ('listing_review','seller_verification','violation_triage',
                      'investigation_case_work','enforcement_execution','appeal_review','report_generation','data_sync')),
  assigned_team     text not null,
  processing_time   numeric(10,2) not null check (processing_time >= 0),
  sla_status        text not null check (sla_status in ('met','breached')),
  automation_status text not null check (automation_status in ('manual','semi_automated','automated')),
  error_type        text not null check (error_type in ('none','data_mismatch','timeout','missing_document','system_error',
                      'manual_rework','duplicate_case')),
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);
create index on governance.operational_events (event_timestamp);
create index on governance.operational_events (process_name, event_timestamp);

-- --------------------------------------------------------------------------------------------- seller side tables
create table governance.seller_kyc_checks (
  kyc_check_id bigint generated always as identity primary key,
  seller_id    text not null references governance.sellers,
  kyc_status   text check (kyc_status in ('verified','pending','unverified','rejected')),
  kyc_document text not null,
  checked_at   timestamptz not null,
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);
create index on governance.seller_kyc_checks (seller_id);

create table governance.seller_watchlist (
  seller_id       text primary key references governance.sellers,
  seller_name     text not null,
  seller_location text,
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);

create table governance.seller_notes (
  note_id       bigint generated always as identity primary key,
  seller_id     text not null references governance.sellers,
  note_date     timestamptz not null,
  reviewer_note text not null,
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);
create index on governance.seller_notes (seller_id);

-- --------------------------------------------------------------------------------------------- documents (RAG source)
create table governance.documents (
  doc_id              text primary key,
  source_file         text not null unique,
  format              text not null,
  doc_type            text not null,
  title               text not null,
  doc_date            timestamptz,
  is_marked_fictional boolean not null,
  char_count          integer not null,
  page_count          integer,
  email_from          text,
  email_to            text,
  message_id          text,
  in_reply_to         text,
  ocr_used            boolean not null default false,
  sha256              text not null,
  text                text not null,
  policy_codes        text, incident_codes text, seller_ids text, investigation_ids text, appeal_ids text, enforcement_ids text,
  etl_batch_id        text not null,
  loaded_at           timestamptz not null default now()
);

create table governance.document_chunks (
  chunk_id     text primary key,
  doc_id       text not null references governance.documents on delete cascade,
  chunk_no     integer not null,
  source_file  text not null,
  doc_type     text not null,
  title        text not null,
  text         text not null,
  char_count   integer not null,
  policy_codes text,
  etl_batch_id text not null,
  loaded_at    timestamptz not null default now(),
  unique (doc_id, chunk_no)
);

-- --------------------------------------------------------------------------------------------- ETL audit
create table governance.etl_file_log (
  etl_batch_id text not null, file text not null, sha256 text, size_bytes bigint, ext_format text, detected_format text,
  format_mismatch boolean, condition text, role text, handler text, entities text, status text not null,
  rows_extracted integer, rows_good integer, rows_rejected integer, rows_duplicate integer,
  started_at timestamptz, finished_at timestamptz, duration_ms integer, message text,
  primary key (etl_batch_id, file)
);

create table governance.etl_load_log (
  load_id      bigint generated always as identity primary key,
  etl_batch_id text not null,
  mode         text not null check (mode in ('initial','replace')),
  status       text not null check (status in ('completed','failed')),
  table_counts jsonb not null,
  started_at   timestamptz not null,
  finished_at  timestamptz not null default now(),
  loaded_by    text not null default current_user
);

-- --------------------------------------------------------------------------------------------- ML hold-out (no reader access)
create table governance_ml.seller_labels (
  seller_id          text primary key,
  true_archetype     text not null,
  is_high_risk_truth boolean not null,
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);
create table governance_ml.violation_labels (
  violation_id      text primary key,
  is_true_violation boolean not null,
  decision_channel  text not null,
  dq_flags text, source_file text not null, source_ref text not null, etl_batch_id text not null, loaded_at timestamptz not null default now()
);

-- --------------------------------------------------------------------------------------------- base views (security_invoker: caller's rights and RLS apply)
create view governance.v_seller_overview with (security_invoker = true) as
select s.seller_id, s.seller_name, s.seller_category, s.seller_status, s.verification_status, s.country,
       s.registration_date, s.account_age_days,
       coalesce(t.txn_count, 0)       as txn_count,
       coalesce(t.gmv, 0)             as gmv,
       t.refund_rate, t.chargeback_rate, t.avg_rating,
       coalesce(v.violation_count, 0) as violation_count,
       coalesce(v.confirmed_count, 0) as confirmed_violation_count,
       coalesce(e.enforcement_count, 0) as enforcement_count,
       (w.seller_id is not null)      as on_watchlist
from governance.sellers s
left join (select seller_id, count(*) txn_count, sum(order_value) gmv,
                  avg((refund_status = 'refunded')::int)::numeric(6,4) refund_rate,
                  avg((payment_status = 'chargeback')::int)::numeric(6,4) chargeback_rate,
                  avg(customer_rating)::numeric(3,2) avg_rating
           from governance.transactions group by seller_id) t using (seller_id)
left join (select seller_id, count(*) violation_count, count(*) filter (where violation_status = 'confirmed') confirmed_count
           from governance.violations group by seller_id) v using (seller_id)
left join (select seller_id, count(*) enforcement_count from governance.enforcement group by seller_id) e using (seller_id)
left join governance.seller_watchlist w using (seller_id);

create view governance.v_violation_monthly with (security_invoker = true) as
select date_trunc('month', violation_date)::date as month, violation_type, violation_severity, detection_source,
       count(*) as violations,
       count(*) filter (where violation_status = 'confirmed') as confirmed,
       count(*) filter (where violation_status = 'dismissed') as dismissed
from governance.violations
group by 1, 2, 3, 4;

create view governance.v_ops_sla_daily with (security_invoker = true) as
select event_timestamp::date as day, process_name, assigned_team,
       count(*) as events,
       avg(processing_time)::numeric(10,2) as avg_processing_time,
       avg((sla_status = 'breached')::int)::numeric(6,4) as breach_rate,
       avg((error_type <> 'none')::int)::numeric(6,4) as error_rate,
       avg((automation_status = 'automated')::int)::numeric(6,4) as automated_share
from governance.operational_events
group by 1, 2, 3;

-- --------------------------------------------------------------------------------------------- read-only role
-- Created without a password, so it cannot log in yet. The owner sets the password in the Supabase SQL editor:
--   alter role gov_reader with password '<long random value>';
do $$ begin
  if not exists (select 1 from pg_roles where rolname = 'gov_reader') then
    create role gov_reader login nosuperuser nocreatedb nocreaterole noinherit noreplication nobypassrls connection limit 10;
  end if;
end $$;
alter role gov_reader set default_transaction_read_only = on;
alter role gov_reader set statement_timeout = '30s';
alter role gov_reader set search_path = governance;

grant usage on schema governance to gov_reader;
grant select on all tables in schema governance to gov_reader;
revoke select on governance.schema_migrations from gov_reader;

-- --------------------------------------------------------------------------------------------- RLS: on for every table, default deny.
-- Only gov_reader gets a read policy. anon/authenticated get nothing. The table owner (migration/loader) is not subject to RLS.
do $$
declare t record;
begin
  for t in select n.nspname, c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
           where n.nspname in ('governance', 'governance_ml') and c.relkind = 'r'
  loop
    execute format('alter table %I.%I enable row level security', t.nspname, t.relname);
    if t.nspname = 'governance' and t.relname <> 'schema_migrations' then
      execute format('create policy gov_reader_select on %I.%I for select to gov_reader using (true)', t.nspname, t.relname);
    end if;
  end loop;
end $$;

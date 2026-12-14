-- 0003_agent_governance.sql
-- FICTIONAL portfolio simulation. AI agent audit log, investigation findings and the human-in-the-loop review queue,
-- plus role gov_agent for the local governance API (used by the duplicated n8n workflow).
-- Only adds objects in schema governance and one role. Nothing is dropped.

-- Every agent run, success or error. Rows are never updated or deleted (no grant allows it).
create table governance.ai_agent_executions (
  execution_id       uuid primary key default gen_random_uuid(),
  n8n_execution_id   text,
  session_id         text,
  channel            text not null check (channel in ('chat', 'webhook', 'api')),
  intent             text not null check (intent in ('risk', 'policy', 'investigation', 'rca', 'reporting', 'unknown')),
  agent              text not null check (agent in ('risk_detection', 'policy_analysis', 'investigation',
                                                     'root_cause_analysis', 'reporting', 'router')),
  input_text         text not null check (char_length(input_text) between 1 and 2000),
  input_sha256       text not null check (input_sha256 ~ '^[0-9a-f]{64}$'),
  seller_id          text references governance.sellers,
  model_id           text not null,
  tools_used         jsonb not null default '[]',
  evidence           jsonb not null default '[]',
  response_text      text check (char_length(response_text) <= 20000),
  recommended_action text not null default 'none' check (recommended_action in ('none', 'monitor', 'request_information',
                       'warning', 'listing_removal', 'product_restriction', 'fund_hold', 'temporary_suspension', 'permanent_ban')),
  recommendation     jsonb,
  confidence         numeric(4,3) check (confidence between 0 and 1),
  status             text not null check (status in ('success', 'error', 'blocked')),
  error_message      text check (char_length(error_message) <= 500),
  latency_ms         integer check (latency_ms >= 0),
  requires_review    boolean not null default false,
  created_at         timestamptz not null default now()
);
create index on governance.ai_agent_executions (created_at);
create index on governance.ai_agent_executions (seller_id);
create index on governance.ai_agent_executions (agent, status);

-- Findings an agent reported, each labelled as confirmed fact, correlation or hypothesis.
create table governance.investigation_findings (
  finding_id    bigint generated always as identity primary key,
  execution_id  uuid not null references governance.ai_agent_executions,
  seller_id     text references governance.sellers,
  finding_type  text not null check (finding_type in ('confirmed', 'correlation', 'hypothesis')),
  statement     text not null check (char_length(statement) between 1 and 2000),
  evidence      jsonb not null default '[]',
  created_at    timestamptz not null default now()
);
create index on governance.investigation_findings (execution_id);
create index on governance.investigation_findings (seller_id);

-- Human review queue. The AI recommendation columns are fixed at insert; only the decision columns can change,
-- once, from 'pending'. Nothing here executes an enforcement action.
create table governance.human_review_decisions (
  review_id          bigint generated always as identity primary key,
  execution_id       uuid not null unique references governance.ai_agent_executions,
  seller_id          text references governance.sellers,
  recommended_action text not null,
  rationale          text check (char_length(rationale) <= 4000),
  ai_confidence      numeric(4,3) check (ai_confidence between 0 and 1),
  risk_category      text check (risk_category in ('low', 'medium', 'high', 'critical')),
  review_priority    text not null check (review_priority in ('critical', 'high', 'normal')),
  review_reason      text not null,
  status             text not null default 'pending' check (status in ('pending', 'approved', 'rejected', 'modified')),
  reviewer           text check (reviewer ~ '^[A-Za-z0-9 ._@-]{2,80}$'),
  final_action       text check (final_action in ('none', 'monitor', 'request_information', 'warning', 'listing_removal',
                       'product_restriction', 'fund_hold', 'temporary_suspension', 'permanent_ban')),
  reviewer_feedback  text check (char_length(reviewer_feedback) <= 2000),
  is_override        boolean,
  final_outcome      text,
  decided_at         timestamptz,
  created_at         timestamptz not null default now(),
  check ((status = 'pending') = (decided_at is null)),
  check (status = 'pending' or (reviewer is not null and final_action is not null and is_override is not null))
);
create index on governance.human_review_decisions (status, review_priority);

-- Full-text search over policy documents (policy retrieval without an embedding service; see docs/AGENTS.md).
create index document_chunks_fts on governance.document_chunks
  using gin (to_tsvector('english', title || ' ' || text));

create view governance.v_review_queue with (security_invoker = true) as
select h.review_id, h.status, h.review_priority, h.created_at, h.seller_id, s.seller_name,
       h.recommended_action, h.ai_confidence, h.risk_category, h.review_reason, h.rationale,
       r.rule_score, r.ml_probability, r.anomaly_score, e.agent, e.input_text, e.execution_id
from governance.human_review_decisions h
join governance.ai_agent_executions e using (execution_id)
left join governance.sellers s on s.seller_id = h.seller_id
left join governance.risk_scores r on r.seller_id = h.seller_id;

create view governance.v_agent_activity with (security_invoker = true) as
select created_at::date as day, agent, status, count(*) as executions,
       avg(latency_ms)::integer as avg_latency_ms,
       count(*) filter (where requires_review) as sent_to_review,
       avg(confidence)::numeric(4,3) as avg_confidence
from governance.ai_agent_executions group by 1, 2, 3;

create view governance.v_hitl_summary with (security_invoker = true) as
select recommended_action, count(*) as reviews,
       count(*) filter (where status = 'pending') as pending,
       count(*) filter (where status = 'approved') as approved,
       count(*) filter (where status = 'rejected') as rejected,
       count(*) filter (where status = 'modified') as modified,
       avg(is_override::int) filter (where status <> 'pending')::numeric(4,3) as override_rate
from governance.human_review_decisions group by 1;

-- Role for the governance API: reads governance, writes only the audit and review tables.
-- Created without a password; the owner sets one (docs/AGENTS.md).
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'gov_agent') then
    create role gov_agent login noinherit connection limit 10;
  end if;
end $$;
alter role gov_agent set statement_timeout = '30s';
alter role gov_agent set search_path = governance;
alter role gov_agent set idle_in_transaction_session_timeout = '60s';

grant usage on schema governance to gov_agent;
grant select on all tables in schema governance to gov_agent;
revoke select on governance.schema_migrations, governance.etl_file_log, governance.etl_load_log from gov_agent;
grant insert on governance.ai_agent_executions, governance.investigation_findings,
                governance.human_review_decisions to gov_agent;
grant update (status, reviewer, final_action, reviewer_feedback, is_override, final_outcome, decided_at)
  on governance.human_review_decisions to gov_agent;

do $$
declare t text;
begin
  -- new tables: RLS on, same read policy for gov_reader as every other table
  foreach t in array array['ai_agent_executions', 'investigation_findings', 'human_review_decisions'] loop
    execute format('alter table governance.%I enable row level security', t);
    execute format('create policy gov_reader_select on governance.%I for select to gov_reader using (true)', t);
    execute format('grant select on governance.%I to gov_reader', t);
  end loop;
  -- gov_agent read policy on every governance table it can select
  for t in select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
           where n.nspname = 'governance' and c.relkind = 'r'
             and c.relname not in ('schema_migrations', 'etl_file_log', 'etl_load_log') loop
    execute format('create policy gov_agent_select on governance.%I for select to gov_agent using (true)', t);
  end loop;
end $$;

create policy gov_agent_insert on governance.ai_agent_executions for insert to gov_agent with check (true);
create policy gov_agent_insert on governance.investigation_findings for insert to gov_agent with check (true);
create policy gov_agent_insert on governance.human_review_decisions for insert to gov_agent with check (status = 'pending');
create policy gov_agent_decide on governance.human_review_decisions for update to gov_agent
  using (status = 'pending') with check (status in ('approved', 'rejected', 'modified'));

grant select on governance.v_review_queue, governance.v_agent_activity, governance.v_hitl_summary to gov_reader, gov_agent;

-- Lets the migration owner run checks as gov_agent (set role) without holding its privileges.
do $$
begin
  execute format('grant gov_agent to %I with inherit false, set true', current_user);
end $$;

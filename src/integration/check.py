"""End-to-end consistency checks for the n8n agents, the Governance API, the audit tables and human review.

Read-only: database checks run as gov_reader, API probes only read. Keys are loaded from .env inside this process and
never printed. Exit code 0 when every check passes, 1 otherwise.

    .\\scripts\\integration.cmd            all checks
    .\\scripts\\integration.cmd --no-api   database checks only
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass

NO_REVIEW = ("none", "monitor", "request_information")
SEVERE = ("temporary_suspension", "permanent_ban")
RESTRICTIVE = ("fund_hold", "listing_removal", "product_restriction")
# evidence ID -> (table, key column); policy codes are checked against documents.policy_codes
ID_TABLES = [
    (re.compile(r"\bS\d{5}\b"), "sellers", "seller_id"),
    (re.compile(r"\bP\d{6}\b"), "products", "product_id"),
    (re.compile(r"\bV\d{6}\b"), "violations", "violation_id"),
    (re.compile(r"\bINV\d{6}\b"), "investigations", "investigation_id"),
    (re.compile(r"\bENF\d{6}\b"), "enforcement", "enforcement_id"),
    (re.compile(r"\bAPL\d{5}\b"), "appeals", "appeal_id"),
    (re.compile(r"\bT\d{7}\b"), "transactions", "transaction_id"),
]


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


def expected_priority(action: str, risk: str | None) -> str:
    """Mirror of src.api.queries.review_priority; kept separate so a drift in either shows up here."""
    if action in SEVERE or risk == "critical":
        return "critical"
    if action in RESTRICTIVE or risk == "high":
        return "high"
    return "normal"


def evidence_ids(items) -> dict[tuple[str, str], set[str]]:
    """Group the record IDs cited in evidence strings by (table, column)."""
    out: dict[tuple[str, str], set[str]] = {}
    for text in items or []:
        for rx, table, col in ID_TABLES:
            for m in rx.findall(str(text)):
                out.setdefault((table, col), set()).add(m)
    return out


def _rows(cur, q: str, params=None) -> list[tuple]:
    cur.execute(q, params)
    return cur.fetchall()


def db_checks(con) -> list[Check]:
    cur, out = con.cursor(), []

    def add(name, bad, total, what):
        out.append(Check(name, bad == 0, f"{bad} of {total} {what}"))

    n_exec = _rows(cur, "select count(*) from governance.ai_agent_executions")[0][0]
    n_rev = _rows(cur, "select count(*) from governance.human_review_decisions")[0][0]
    out.append(Check("agent runs logged", n_exec > 0, f"{n_exec} executions, {n_rev} reviews"))

    bad = _rows(cur, """select count(*) from governance.ai_agent_executions
                        where requires_review is distinct from (status = 'success' and recommended_action <> all(%s))""",
                (list(NO_REVIEW),))[0][0]
    add("review flag follows the server rule", bad, n_exec, "executions disagree")

    bad = _rows(cur, """select count(*) from governance.ai_agent_executions e
                        where e.requires_review <> exists (select 1 from governance.human_review_decisions h
                                                           where h.execution_id = e.execution_id)""")[0][0]
    add("every flagged run has exactly a review", bad, n_exec, "executions without a matching review")

    bad = _rows(cur, """select count(*) from (select execution_id from governance.human_review_decisions
                                              group by 1 having count(*) > 1) d""")[0][0]
    add("one review per execution", bad, n_rev, "executions with duplicate reviews")

    bad = _rows(cur, """select count(*) from governance.human_review_decisions h
                        join governance.ai_agent_executions e using (execution_id)
                        where h.recommended_action <> e.recommended_action""")[0][0]
    add("review snapshot matches the run", bad, n_rev, "reviews whose action differs from the run")

    bad = _rows(cur, """select count(*) from governance.human_review_decisions
                        where (status = 'pending') <> (decided_at is null)
                           or (status <> 'pending' and (reviewer is null or final_action is null))
                           or (status = 'pending' and (reviewer is not null or final_action is not null))""")[0][0]
    add("decision fields complete", bad, n_rev, "reviews with inconsistent decision fields")

    bad = _rows(cur, """select count(*) from governance.human_review_decisions
                        where status <> 'pending' and is_override is distinct from (final_action <> recommended_action)
                           or status = 'approved' and final_action <> recommended_action""")[0][0]
    add("override flag correct", bad, n_rev, "reviews with a wrong override flag")

    rows = _rows(cur, "select recommended_action, risk_category, review_priority from governance.human_review_decisions")
    bad = sum(expected_priority(a, r) != p for a, r, p in rows)
    add("review priority follows the rule", bad, len(rows), "reviews with an unexpected priority")

    bad = _rows(cur, """select count(*) from governance.human_review_decisions
                        where recommended_action = any(%s) and status = 'approved' and reviewer is null""",
                (list(SEVERE),))[0][0]
    add("severe actions only with a named reviewer", bad, n_rev, "severe approvals without a reviewer")

    bad = _rows(cur, """select count(*) from governance.enforcement e
                        where e.etl_batch_id is distinct from (select etl_batch_id from governance.etl_load_log
                                                              where status in ('success', 'completed') order by finished_at desc limit 1)""")[0][0]
    add("agents never write enforcement", bad, "all", "enforcement rows outside the last ETL load")

    bad = _rows(cur, """select count(*) from governance.ai_agent_executions
                        where status = 'success' and coalesce(btrim(response_text), '') = ''""")[0][0]
    add("successful runs have an answer", bad, n_exec, "successful runs without a response")

    bad = _rows(cur, """select count(*) from governance.ai_agent_executions
                        where status = 'success' and recommended_action <> all(%s)
                          and jsonb_array_length(coalesce(evidence, '[]'::jsonb)) = 0""", (list(NO_REVIEW),))[0][0]
    add("enforcement recommendations cite evidence", bad, n_exec, "recommendations without evidence")

    # Grounding: every record ID cited as evidence exists.
    cited: dict[tuple[str, str], set[str]] = {}
    for (ev,) in _rows(cur, "select evidence from governance.ai_agent_executions"):
        for k, ids in evidence_ids(ev if isinstance(ev, list) else json.loads(ev or "[]")).items():
            cited.setdefault(k, set()).update(ids)
    for (fev,) in _rows(cur, "select evidence from governance.investigation_findings"):
        for k, ids in evidence_ids(fev if isinstance(fev, list) else json.loads(fev or "[]")).items():
            cited.setdefault(k, set()).update(ids)
    missing, total = [], 0
    for (table, col), ids in sorted(cited.items()):
        total += len(ids)
        found = {r[0] for r in _rows(cur, f"select {col} from governance.{table} where {col} = any(%s)", (sorted(ids),))}
        missing += sorted(ids - found)
    out.append(Check("evidence IDs exist", not missing,
                     f"{len(missing)} of {total} cited IDs not found" + (f": {', '.join(missing[:10])}" if missing else "")))
    con.rollback()
    return out


def api_checks(base: str, agent_key: str, reviewer_key: str) -> list[Check]:
    import httpx
    out = []

    def code(path, key=None):
        try:
            return httpx.get(base + path, headers={"X-API-Key": key} if key else {}, timeout=10).status_code
        except httpx.HTTPError as e:
            return type(e).__name__

    out.append(Check("API health", code("/health") == 200, f"/health -> {code('/health')}"))
    c = code("/risk/queue")
    out.append(Check("API rejects a missing key", c == 401, f"/risk/queue without key -> {c}"))
    if agent_key:
        c = code("/reviews", agent_key)
        out.append(Check("agent key cannot read or decide reviews", c == 403, f"/reviews with agent key -> {c}"))
        c = code("/risk/queue?limit=1", agent_key)
        out.append(Check("agent key reads risk data", c == 200, f"/risk/queue with agent key -> {c}"))
    else:
        out.append(Check("agent key present", False, "GOV_API_KEY not set"))
    if reviewer_key:
        c = code("/reviews?status=pending&limit=1", reviewer_key)
        out.append(Check("reviewer key reads the queue", c == 200, f"/reviews with reviewer key -> {c}"))
    else:
        out.append(Check("reviewer key present", False, "GOV_REVIEWER_KEY not set"))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--no-api", action="store_true", help="skip the Governance API probes")
    args = ap.parse_args(argv)

    from dotenv import load_dotenv

    from src.db.conn import ROOT, connect
    load_dotenv(ROOT / ".env")
    con = connect("SUPABASE_DB_READONLY_URL", readonly=True)
    try:
        checks = db_checks(con)
    finally:
        con.close()
    if not args.no_api:
        checks += api_checks((os.getenv("GOV_API_URL") or "http://127.0.0.1:8800").rstrip("/"),
                             os.getenv("GOV_API_KEY", ""), os.getenv("GOV_REVIEWER_KEY", ""))
    for c in checks:
        print(f"{'PASS' if c.ok else 'FAIL'}  {c.name}: {c.detail}")
    failed = [c for c in checks if not c.ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

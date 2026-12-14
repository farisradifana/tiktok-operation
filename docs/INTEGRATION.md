# System Integration (Phase 8)

Fictional simulation: synthetic data and fictional policies. Nothing here describes TikTok's real systems, data or policy.

## How the parts connect

```
Reviewer (browser)                    n8n (127.0.0.1:5678, published duplicate workflow)
   |                                     |  Chat Trigger / Webhook (X-Webhook-Key) / Telegram
   v                                     v
Dashboard (Streamlit, 127.0.0.1:8501)   Router + 5 agents (risk, policy, investigation, RCA, reporting)
   |  reads: gov_reader (read-only)      |  tools: HTTP GET with agent key (X-API-Key)
   |  decisions: reviewer key ---------> Governance API (FastAPI, 127.0.0.1:8800)
   |                                     |  role gov_agent, fixed parameterized SQL
   v                                     v
                Supabase Postgres, schema governance
                ai_agent_executions -> investigation_findings
                                    -> human_review_decisions (pending -> approved / rejected / modified)
```

- The agents never touch the database directly and never write enforcement. They read through fixed API routes and
  log each run with `POST /audit/executions`.
- The server, not the model, decides whether a run needs a human: any successful run that recommends an action other
  than `none`, `monitor` or `request_information` gets a pending review. Priority: `critical` for suspension or ban or
  a seller in the critical risk category, `high` for fund hold, listing removal, product restriction or a high-risk
  seller, otherwise `normal`.
- The dashboard's **Human review** page (Operate group) is the reviewer's screen. It lists the queue, shows the
  question and the AI rationale, and records a decision through `POST /reviews/{id}/decision` with the reviewer key.
  A decision is recorded once (a second attempt gets 409) and nothing is executed: an authorized operator would apply
  it in the source system.
- The dashboard's **Ask the agents** page sends questions to the n8n webhook (`dashboard/queries/agent_chat.py`):
  `POST {N8N_BASE_URL}/webhook/{N8N_GOVERNANCE_WEBHOOK_PATH}` with `{chatInput, sessionId}` and header
  `X-Webhook-Key` = `GOV_WEBHOOK_KEY` (same value as the n8n credential "Governance Webhook Key"). Only an n8n address
  on this machine is accepted, redirects are not followed, the timeout is 180 s, and the reply is validated (answer
  text, execution UUID, review id). Run details come from the audit table through the read-only role.
- The reviewer key is read from `.env` on the server (`dashboard/queries/review_api.py`) and never reaches the
  browser. The client only accepts an API address on this machine (`GOV_API_URL`, default `http://127.0.0.1:8800`).

## Run it

Three local processes, each in its own terminal:

```powershell
.\scripts\api.cmd
```

```powershell
.\scripts\dashboard.cmd
```

n8n runs as before (owner's install). Then open http://127.0.0.1:8501 and the n8n chat of the duplicate workflow.

## Integration checks

```powershell
.\scripts\integration.cmd
```

Read-only (role `gov_reader`, plus GET probes of the API). Exit code 0 only when every check passes.

| Check | Rule |
|---|---|
| agent runs logged | at least one execution exists |
| review flag follows the server rule | `requires_review` = success and action not in (none, monitor, request_information) |
| every flagged run has exactly a review | flagged runs have a review row; unflagged runs have none |
| one review per execution | no duplicates |
| review snapshot matches the run | review's recommended action = run's recommended action |
| decision fields complete | pending rows have no reviewer/decision time; decided rows have reviewer, final action and time |
| override flag correct | `is_override` = final action differs from the recommendation; approvals never override |
| review priority follows the rule | priority recomputed independently from action + risk category |
| severe actions only with a named reviewer | no approved suspension or ban without a reviewer |
| agents never write enforcement | every enforcement row belongs to the last ETL load |
| successful runs have an answer | no empty responses |
| enforcement recommendations cite evidence | an enforcement recommendation has at least one evidence item |
| evidence IDs exist | every seller, product, violation, investigation, enforcement, appeal and transaction ID cited in evidence or findings exists in the database (grounding check against hallucinated IDs) |
| API probes | `/health` 200; no key 401; agent key 403 on `/reviews`; agent key 200 on reads; reviewer key 200 on `/reviews` |

## Tests

- `tests/test_integration.py` (offline): priority rule mirrors the API; evidence-ID extraction; review client refuses
  non-local API addresses and a missing key, validates decisions before sending, and maps 409 to a clear message.
- `tests/test_api.py`: unit tests prove the agent key gets 403 on the review endpoints and the reviewer key cannot
  write the audit log. The live test (`GOV_LIVE_TESTS=1`) runs the full audit -> review -> decision flow as role
  `gov_agent`, including 409 on a second decision, inside one transaction that is always rolled back.
- `tests/test_dashboard.py`: every page, including Human review, renders an error state when the database or the API
  is down.

## Results (2026-12-13)

| Command | Result |
|---|---|
| `GOV_LIVE_TESTS=1 pytest tests/test_api.py tests/test_integration.py` | 56 passed |
| `pytest tests/test_integration.py tests/test_dashboard.py` | 62 passed, 2 live skipped |
| `.\scripts\integration.cmd` | 17 of 18 passed. Failing: "agent runs logged: 0 executions" |

The one open item is real end-to-end traffic: no message has gone through the published n8n workflow while the API was
running, so `ai_agent_executions` is empty. To close it, start the API, send a few messages in the n8n chat (one
should ask for an enforcement action, for example "Should we suspend seller S00025?"), decide the review on the Human
review page, then run `.\scripts\integration.cmd` again.

## Limitations

- Everything runs on one machine. There is no hosted deployment; that would need the owner's approval.
- The reviewer identity is a free-text name validated by pattern. There is no per-person login; whoever holds the
  reviewer key on this machine can decide.
- The evidence check confirms cited IDs exist; it does not prove the AI's statement about them is correct. That
  remains the reviewer's job.

## Telegram assistant asks the governance agents (2026-12-13)

- The Telegram assistant (`AI Agent` of the duplicate) has a second tool, `Governance Agents`
  (`httpRequestTool`). It POSTs `{chatInput, sessionId: "tg-<chat id>"}` to the workflow's own
  Governance Webhook (`http://127.0.0.1:5678/webhook/governance-chat`) with the `Governance Webhook Key`
  credential. So every Telegram governance question goes through the intent router, the audit log and
  the human-review rules. Audit rows show channel `webhook` and a session ID that starts with `tg-`.
- The assistant's rules name the tool, limit it to questions about the fictional simulation, and say to
  keep the review number and the statement that no enforcement action has been taken.
- Built by `Builder.telegram_tool()` in `src/n8n_build/build.py`, tested in `tests/test_workflow.py`.
  It was applied to the live workflow and published on 2026-12-13 (backup of the version before it in
  the session scratchpad). The committed export was not rebuilt.
- Needs the Governance API running (`.\scripts\api.cmd`).
- Known limit: the original `allowed` node lets any Telegram user who opens a private chat with the bot
  through, so any such user can ask the governance agents (synthetic data, read-only tools, pending
  reviews only).

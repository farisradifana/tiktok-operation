"""Human review: AI recommendations wait here for a human decision.

The page reads the queue from the Governance API with the reviewer key (server side, loopback only). A decision is
the only write: POST /api/reviews/{id}/decision forwards it, and the Governance API records it once and never
executes enforcement (fictional simulation).
"""
from __future__ import annotations

import pandas as pd

from dashboard.components import tables as col
from dashboard.metrics.logic import compact, label, pct
from dashboard.queries import review_api as api
from dashboard.web import view as v

SEVERE = {"fund_hold", "temporary_suspension", "permanent_ban"}
FORM_KEYS = ["review_id", "seller_id", "recommended_action", "review_priority", "risk_category", "input_text",
             "rationale"]


def build(ctx: v.Ctx) -> dict:
    p = v.Page("Human review", "Which AI recommendations wait for a human decision, and what did reviewers decide?",
               ctx.f, compare=False)
    try:
        pending = pd.DataFrame(api.reviews("pending"))
        decided = pd.concat([pd.DataFrame(api.reviews(s, 50)) for s in ("approved", "rejected", "modified")],
                            ignore_index=True)
    except api.ReviewUnavailable as e:
        p.add(v.error("Review service unavailable",
                      f"{e}. Start it with .\\scripts\\api.cmd and check GOV_REVIEWER_KEY in .env."))
        return p.to_dict()

    critical = int((pending["review_priority"] == "critical").sum()) if not pending.empty else 0
    age_h = ((pd.Timestamp.now(tz="UTC") - pd.to_datetime(pending["created_at"], utc=True)).dt.total_seconds() / 3600
             ).max() if not pending.empty else None
    override = decided["status"].ne("approved").mean() if not decided.empty else None
    p.kpis([
        v.tile("Waiting", compact(len(pending)), "AI recommendations with an enforcement action that no human has "
               "decided yet."),
        v.tile("Critical", compact(critical), "Waiting reviews for suspension or ban, or for a seller in the critical "
               "risk category."),
        v.tile("Oldest wait", "—" if age_h is None else f"{age_h:.1f} h",
               "Hours since the oldest waiting recommendation was logged."),
        v.tile("Not approved as recommended", pct(override), "Share of the latest decided reviews that were rejected "
               "or modified (human override)."),
    ], cols=4)

    c = v.Card("Waiting for a decision", help="Most urgent first. Select a row to decide.")
    if pending.empty:
        c.add(v.empty("Nothing waiting", "check"))
    else:
        for k in FORM_KEYS:
            if k not in pending:
                pending[k] = None
        view = pending.assign(action=pending["recommended_action"].map(label),
                              created_at=pd.to_datetime(pending["created_at"], utc=True))
        c.add(v.table(view, "AI recommendations waiting for human review.", select={"form": "review", "slot": "hr_form"},
                      keys=FORM_KEYS,
                      order=["review_id", "review_priority", "created_at", "seller_id", "seller_name", "action",
                             "ai_confidence", "risk_category", "rule_score", "agent"],
                      config={"review_id": "Review", "review_priority": "Priority",
                              "created_at": col.datetime("Logged", format="D MMM HH:mm"),
                              "seller_id": "Seller", "seller_name": "Name", "action": "Recommended",
                              "ai_confidence": col.number("AI confidence", format="%.2f"),
                              "risk_category": "Risk", "rule_score": col.number("Rule score", format="%.0f"),
                              "agent": "Agent"}))
    p.add(c)
    p.add({"kind": "review_form", "id": "hr_form", "decisions": [[d, label(d)] for d in api.DECISIONS],
           "actions": [[a, label(a)] for a in api.ACTIONS], "severe": sorted(SEVERE)})

    c = v.Card("Decided", help="Latest decisions from the Governance API.")
    if decided.empty:
        c.add(v.empty("No decisions yet"))
    else:
        d = decided.sort_values("created_at", ascending=False).assign(
            action=decided["recommended_action"].map(label), created_at=pd.to_datetime(decided["created_at"], utc=True))
        c.add(v.table(d, "Latest human review decisions.", height=260,
                      order=["review_id", "status", "created_at", "seller_id", "action", "review_priority", "agent"],
                      config={"review_id": "Review", "status": "Decision",
                              "created_at": col.datetime("Logged", format="D MMM HH:mm"),
                              "seller_id": "Seller", "action": "Recommended", "review_priority": "Priority",
                              "agent": "Agent"}))
    p.add(c)

    c = v.Card("Recent agent runs", help="Latest n8n agent executions logged through the Governance API.")
    runs = ctx.data_by("AGENT_RECENT")
    if runs.empty:
        c.add(v.empty("No agent runs logged yet", "hub"))
    else:
        c.add(v.table(runs, "Latest AI agent executions.", height=320, config={
            "created_at": col.datetime("Time", format="D MMM HH:mm:ss"), "agent": "Agent",
            "intent": "Intent", "channel": "Channel", "seller_id": "Seller", "status": "Status",
            "recommended_action": "Recommended", "confidence": col.number("Conf.", format="%.2f"),
            "requires_review": col.check("Review"), "latency_ms": "ms",
            "evidence_items": "Evidence", "question": "Question", "answer": "Answer", "review_id": "Review ID",
            "review_status": "Review status"}))
    p.add(c)
    return p.to_dict()


DRILLS: dict = {}

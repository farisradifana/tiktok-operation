"""Ask the agents: the chat lives in the browser; the server only relays questions (POST /api/ask).

Questions go to the published duplicate workflow's webhook (server side, key from .env). The router picks one of
five agents; every answer is logged through the Governance API, and an enforcement recommendation becomes a pending
human review. The agents never act on their own (fictional simulation).
"""
from __future__ import annotations

from dashboard.metrics.logic import label
from dashboard.queries import agent_chat as chat
from dashboard.web import view as v

SUGGESTIONS = [
    ("person_alert", "Risk of seller S00025", "What is the risk level of seller S00025, and why?"),
    ("gavel", "Should we suspend S00025?", "Should we suspend seller S00025? Give the evidence."),
    ("menu_book", "Counterfeit policy", "What does the policy say about counterfeit products?"),
    ("troubleshoot", "Why is SLA dropping?", "Why is investigation SLA dropping this quarter?"),
    ("summarize", "Weekly report", "Give me the weekly governance report."),
]


def build(ctx: v.Ctx) -> dict:
    p = v.Page("Ask the agents", "Ask the AI governance agents about sellers, policies, investigations and "
               "operations.", ctx.f, compare=False)
    p.add({"kind": "chat", "max_chars": chat.MAX_CHARS,
           "placeholder": "Ask about a seller, a policy, investigations or operations",
           "suggestions": [{"icon": i, "label": t, "question": q} for i, t, q in SUGGESTIONS]})
    return p.to_dict()


def details(ctx: v.Ctx, execution_id: str | None) -> dict | None:
    """The audit record of one answer: agent, latency, intent, recommendation, tools and evidence."""
    if not execution_id:
        return None
    try:
        df = ctx.store.query("AGENT_RUN", {"execution_id": execution_id})
    except v.DataUnavailable:
        return None
    if df.empty:
        return None
    d = v.clean(df.iloc[0].to_dict())
    return {"agent": label(d.get("agent") or "agent"), "seconds": round((d.get("latency_ms") or 0) / 1000, 1),
            "intent": label(d.get("intent") or "—"), "recommendation": label(d.get("recommended_action") or "none"),
            "confidence": d.get("confidence"), "findings": d.get("findings") or 0,
            "tools": [str(t) for t in (d.get("tools_used") or [])],
            "evidence": [str(e) for e in (d.get("evidence") or [])[:20]]}


DRILLS: dict = {}

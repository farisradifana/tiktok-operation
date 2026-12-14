"""Ask the agents: chat with the n8n governance agents from the dashboard.

Questions go to the published duplicate workflow's webhook (server side, key from .env). The router picks one of
five agents; every answer is logged through the Governance API, and an enforcement recommendation becomes a pending
human review. The agents never act on their own (fictional simulation).
"""
import uuid

import streamlit as st

from dashboard.components import ui
from dashboard.metrics.logic import label
from dashboard.queries import agent_chat as chat
from dashboard.queries import ask_limits
from dashboard.queries.loaders import DataUnavailable, load_by, read

SUGGESTIONS = {
    ":material/person_alert: Risk of seller S00025": "What is the risk level of seller S00025, and why?",
    ":material/gavel: Should we suspend S00025?": "Should we suspend seller S00025? Give the evidence.",
    ":material/menu_book: Counterfeit policy": "What does the policy say about counterfeit products?",
    ":material/troubleshoot: Why is SLA dropping?": "Why is investigation SLA dropping this quarter?",
    ":material/summarize: Weekly report": "Give me the weekly governance report.",
}

f = ui.filters()
ui.header("Ask the agents", "Ask the AI governance agents about sellers, policies, investigations and operations.",
          f, compare=False)

ss = st.session_state
ss.setdefault("ask_msgs", [])
ss.setdefault("ask_sid", chat.new_session())


def _details(execution_id: str | None) -> dict | None:
    if not execution_id:
        return None
    try:
        df = load_by("AGENT_RUN", execution_id=execution_id)
    except DataUnavailable:
        return None
    if df.empty:
        return None
    r = df.iloc[0].to_dict()
    return {k: (v if not hasattr(v, "item") else v.item()) for k, v in r.items()}


def _show_details(msg: dict) -> None:
    d = msg.get("details")
    if msg.get("review_id"):
        st.page_link("app_pages/human_review.py", label=f"Review #{msg['review_id']} waits for a human decision",
                     icon=":material/how_to_reg:")
    if not d:
        if msg.get("audit_logged") is False:
            st.caption(":material/warning: Not recorded in the audit log. Do not act on this answer.")
        return
    seconds = (d.get("latency_ms") or 0) / 1000
    with st.expander(f"{label(d.get('agent') or 'agent')} · {seconds:.1f} s", type="compact", key=f"ask_d_{msg['id']}"):
        conf = d.get("confidence")
        st.markdown(f"**Intent** {label(d.get('intent') or '—')}  \n"
                    f"**Recommendation** {label(d.get('recommended_action') or 'none')}"
                    f"{'' if conf is None else f' · confidence {conf:.2f}'}  \n"
                    f"**Findings** {d.get('findings') or 0}")
        tools = d.get("tools_used") or []
        if tools:
            st.markdown("**Tools** " + ", ".join(f"`{t}`" for t in tools))
        ev = d.get("evidence") or []
        if ev:
            st.markdown("**Evidence**\n" + "\n".join(f"- `{e}`" for e in ev[:20]))


def _new() -> None:
    ss.ask_msgs = []
    ss.ask_sid = chat.new_session()


prompt = st.chat_input("Ask about a seller, a policy, investigations or operations", max_chars=chat.MAX_CHARS,
                       submit_mode="disable", key="ask_input")

with st.container(horizontal=True, horizontal_alignment="right"):
    st.button("New conversation", icon=":material/add_comment:", type="tertiary", on_click=_new,
              disabled=not ss.ask_msgs)

if not ss.ask_msgs:
    slot = st.empty()
    picked = slot.pills("Try asking", list(SUGGESTIONS), key="ask_suggest", label_visibility="collapsed")
    if picked and not prompt:
        prompt = SUGGESTIONS[picked]
    if prompt:
        slot.empty()

for m in ss.ask_msgs:
    with st.chat_message(m["role"], avatar=":material/hub:" if m["role"] == "assistant" else None):
        st.markdown(m["content"])
        if m["role"] == "assistant":
            _show_details(m)

if prompt:
    ss.ask_msgs.append({"id": uuid.uuid4().hex, "role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant", avatar=":material/hub:"):
        status = st.status(":shimmer[Agents working]", type="compact")
        try:
            with status:
                ask_limits.check(st.context.headers, read)
                reply = chat.ask(prompt, ss.ask_sid)
            status.update(label="Answered", state="complete")
        except ask_limits.LimitReached as e:
            status.update(label="Limit reached", state="error")
            ss.ask_msgs.pop()
            st.warning(str(e), icon=":material/hourglass_top:")
        except (chat.AgentUnavailable, ValueError) as e:
            status.update(label="No answer", state="error")
            ss.ask_msgs.pop()
            st.error(str(e), title="No answer", icon=":material/cloud_off:")
            if ask_limits.limits().enabled:  # hosted dashboard
                st.caption("The agents start with the dashboard and can need a minute after a quiet period. "
                           "Please try again shortly.")
            else:
                st.caption("Start n8n and the Governance API (.\\scripts\\api.cmd), check GOV_WEBHOOK_KEY in .env.")
        else:
            msg = {"id": uuid.uuid4().hex, "role": "assistant", "content": reply.text,
                   "review_id": reply.review_id, "audit_logged": reply.audit_logged,
                   "details": _details(reply.execution_id)}
            ss.ask_msgs.append(msg)
            st.markdown(reply.text)
            _show_details(msg)

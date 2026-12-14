"""Human review: AI recommendations wait here for a human decision.

The dashboard reads with gov_reader. Decisions are the only write: they go to the Governance API with the reviewer
key (server side), which records each decision once and never executes enforcement (fictional simulation).
"""
import pandas as pd
import streamlit as st

from dashboard.components import ui
from dashboard.metrics.logic import compact, label, pct
from dashboard.queries import review_api as api

SEVERE = {"fund_hold", "temporary_suspension", "permanent_ban"}

f = ui.filters()
ui.header("Human review", "Which AI recommendations wait for a human decision, and what did reviewers decide?",
          f, compare=False)

try:
    pending = pd.DataFrame(api.reviews("pending"))
    decided = pd.concat([pd.DataFrame(api.reviews(s, 50)) for s in ("approved", "rejected", "modified")],
                        ignore_index=True)
except api.ReviewUnavailable as e:
    st.error(f"{e}. Start it with .\\scripts\\api.cmd and check GOV_REVIEWER_KEY in .env.",
             title="Review service unavailable", icon=":material/cloud_off:")
    st.stop()

critical = int((pending["review_priority"] == "critical").sum()) if not pending.empty else 0
age_h = ((pd.Timestamp.now(tz="UTC") - pd.to_datetime(pending["created_at"], utc=True)).dt.total_seconds() / 3600
         ).max() if not pending.empty else None
override = decided["status"].ne("approved").mean() if not decided.empty else None
with st.container(horizontal=True, gap="small"):
    st.metric("Waiting", compact(len(pending)), border=True, height="stretch",
              help="AI recommendations with an enforcement action that no human has decided yet.")
    st.metric("Critical", compact(critical), border=True, height="stretch",
              help="Waiting reviews for suspension or ban, or for a seller in the critical risk category.")
    st.metric("Oldest wait", "—" if age_h is None else f"{age_h:.1f} h", border=True, height="stretch",
              help="Hours since the oldest waiting recommendation was logged.")
    st.metric("Not approved as recommended", pct(override), border=True, height="stretch",
              help="Share of the latest decided reviews that were rejected or modified (human override).")

with ui.card("Waiting for a decision", help="Most urgent first. Select a row to decide."):
    if pending.empty:
        ui.empty("Nothing waiting", ":material/check_circle:")
        row = None
    else:
        view = pending.assign(action=pending["recommended_action"].map(label))
        ev = ui.table(view, "AI recommendations waiting for human review.", "hr_pending", select=True,
                      order=["review_id", "review_priority", "created_at", "seller_id", "seller_name", "action",
                             "ai_confidence", "risk_category", "rule_score", "agent"],
                      config={"review_id": "Review", "review_priority": "Priority",
                              "created_at": st.column_config.DatetimeColumn("Logged", format="D MMM HH:mm"),
                              "seller_id": "Seller", "seller_name": "Name", "action": "Recommended",
                              "ai_confidence": st.column_config.NumberColumn("AI confidence", format="%.2f"),
                              "risk_category": "Risk", "rule_score": st.column_config.NumberColumn("Rule score",
                                                                                                    format="%.0f"),
                              "agent": "Agent"})
        row = ui.selected_row(ev, pending)

if row is not None:
    rid, action = int(row["review_id"]), row["recommended_action"]
    with ui.card(f"Review {rid} · {row['seller_id'] or 'no seller'}", key="hr_detail"):
        with st.container(horizontal=True, gap="small"):
            st.badge(label(action), color="red" if action in SEVERE else "orange", icon=":material/gavel:")
            st.badge(f"Priority {row['review_priority']}", color="gray")
            if row.get("risk_category"):
                st.badge(f"Risk {row['risk_category']}", color="gray")
        st.markdown(f"**Question**  \n{row.get('input_text') or '—'}")
        st.markdown(f"**AI rationale**  \n{row.get('rationale') or '—'}")
        with st.form(f"decide_{rid}", border=False):
            decision = st.segmented_control("Decision", list(api.DECISIONS), format_func=label, required=True,
                                            default="approved", key=f"hr_dec_{rid}")
            final = st.selectbox("Final action", api.ACTIONS, format_func=label, key=f"hr_final_{rid}",
                                 help="Used for Modified (required) and Rejected (defaults to None). Approved "
                                      "applies the recommended action.")
            reviewer = st.text_input("Reviewer", max_chars=80, key=f"hr_who_{rid}",
                                     help="Your name or ID, 2-80 letters, digits, spaces or . _ @ -")
            feedback = st.text_area("Feedback", max_chars=2000, key=f"hr_fb_{rid}")
            go = st.form_submit_button("Record decision", type="primary", icon=":material/how_to_reg:")
        if go:
            fa = None if decision == "approved" else final
            try:
                out = api.decide(rid, decision, reviewer, fa, feedback)
            except api.ReviewRejected as e:
                st.error(e.detail, title=f"Not recorded ({e.status})", icon=":material/block:")
            except (api.ReviewUnavailable, ValueError) as e:
                st.error(str(e), title="Not recorded", icon=":material/cloud_off:")
            else:
                st.success(f"{label(out['status'])}: final action {label(out['final_action'])}. "
                           "Nothing is executed automatically.", icon=":material/check_circle:")
                st.button("Refresh queue", icon=":material/refresh:")

with ui.card("Decided", help="Latest decisions from the Governance API."):
    if decided.empty:
        ui.empty("No decisions yet")
    else:
        ui.table(decided.sort_values("created_at", ascending=False).assign(
            action=decided["recommended_action"].map(label)),
            "Latest human review decisions.", "hr_decided", height=260,
            order=["review_id", "status", "created_at", "seller_id", "action", "review_priority", "agent"],
            config={"review_id": "Review", "status": "Decision",
                    "created_at": st.column_config.DatetimeColumn("Logged", format="D MMM HH:mm"),
                    "seller_id": "Seller", "action": "Recommended", "review_priority": "Priority", "agent": "Agent"})

with ui.card("Recent agent runs", help="Latest n8n agent executions logged through the Governance API."):
    runs = ui.data_by("AGENT_RECENT")
    if runs.empty:
        ui.empty("No agent runs logged yet", ":material/hub:")
    else:
        ui.table(runs, "Latest AI agent executions.", "hr_runs", height=320, config={
            "created_at": st.column_config.DatetimeColumn("Time", format="D MMM HH:mm:ss"), "agent": "Agent",
            "intent": "Intent", "channel": "Channel", "seller_id": "Seller", "status": "Status",
            "recommended_action": "Recommended", "confidence": st.column_config.NumberColumn("Conf.", format="%.2f"),
            "requires_review": st.column_config.CheckboxColumn("Review"), "latency_ms": "ms",
            "evidence_items": "Evidence", "question": "Question", "answer": "Answer", "review_id": "Review ID",
            "review_status": "Review status"})

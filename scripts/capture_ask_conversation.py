"""Capture the "Ask the agents" page with a real two-turn conversation, for the portfolio.

Each question starts a live n8n agent run and writes an audit log entry, so this is a separate, opt-in script
(capture_portfolio.py shows the empty page). The questions are read-only: neither asks for an enforcement action, so
no human review is created. Needs the dashboard on 127.0.0.1:8501, n8n and the Governance API running, and Microsoft
Edge. Run with:
    uv run --no-project --with playwright python scripts/capture_ask_conversation.py portfolio
Bounded: 180 s per answer, no retries (a retry would start another agent run). Exit code 1 on any failure.
"""
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1]); OUT.mkdir(exist_ok=True)
URL = "http://127.0.0.1:8501/ask-agents"
QUESTIONS = [
    "What is the risk level of seller S00025, and why?",
    "What does the policy say about counterfeit products?",
]
ANSWER_TIMEOUT_S = 180


def settle(page, deadline_s=60):
    end = time.time() + deadline_s
    while time.time() < end and page.locator('[data-testid="stStatusWidget"]').count():
        time.sleep(0.5)


with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge", headless=True)
    try:
        page = b.new_context(viewport={"width": 1440, "height": 900}, color_scheme="light").new_page()
        page.goto(URL, wait_until="networkidle", timeout=60000)
        page.wait_for_selector('[data-testid="stChatInput"] textarea', timeout=30000)
        settle(page)
        for n, q in enumerate(QUESTIONS, start=1):
            box = page.locator('[data-testid="stChatInput"] textarea')
            box.fill(q)
            box.press("Enter")
            # Done when the n-th assistant answer is in place and the status reads "Answered" (or failed).
            end = time.time() + ANSWER_TIMEOUT_S
            while time.time() < end:
                text = page.locator('body').inner_text()
                if "No answer" in text:
                    sys.exit(f"FAIL agent gave no answer to question {n}")
                done = page.locator('[data-testid="stChatMessage"]').count() >= 2 * n and \
                    page.get_by_text("Agents working").count() == 0
                if done:
                    break
                time.sleep(1)
            else:
                sys.exit(f"FAIL no answer to question {n} within {ANSWER_TIMEOUT_S} s")
            settle(page)
        time.sleep(3)
        # The chat page scrolls inside stMain (stAppScrollToBottomContainer), not the document: measure that.
        page.evaluate("() => document.activeElement && document.activeElement.blur()")
        h = page.evaluate("""() => Math.max(...[...document.querySelectorAll(
                             '[data-testid="stAppScrollToBottomContainer"], [data-testid="stAppViewContainer"]')]
                             .map(e => e.scrollHeight), document.body.scrollHeight)""")
        page.set_viewport_size({"width": 1440, "height": min(int(h) + 40, 12000)})
        time.sleep(3)
        page.screenshot(path=str(OUT / "14_ask_the_agents.png"), full_page=True)
        print("OK   14_ask_the_agents (with conversation)")
    finally:
        b.close()

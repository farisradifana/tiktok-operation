"""Governance dashboard entry point: navigation, global filters, then the selected page.

Run:  scripts\\dashboard.cmd   (Streamlit on http://127.0.0.1:8501)

All data is synthetic. Policies, teams and thresholds are fictional and do not describe any real platform.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from dashboard.components import ui  # noqa: E402
from dashboard.filters import PRESETS, SELLER_ID, Filters, window  # noqa: E402
from dashboard.metrics.logic import label  # noqa: E402
from dashboard.queries.loaders import DataUnavailable, options  # noqa: E402

THEME_CSS = (Path(__file__).parent / "styles" / "theme.css").read_text(encoding="utf-8")

st.set_page_config(page_title="Governance intelligence", page_icon=":material/policy:", layout="wide",
                   initial_sidebar_state="auto")

P = "app_pages/"
PAGES = {
    "Monitor": [
        st.Page(P + "overview.py", title="Executive overview", icon=":material/monitoring:", url_path="overview",
                default=True),
        st.Page(P + "seller_risk.py", title="Seller risk", icon=":material/person_alert:", url_path="seller-risk"),
        st.Page(P + "product_compliance.py", title="Product compliance", icon=":material/inventory_2:",
                url_path="product-compliance"),
    ],
    "Operate": [
        st.Page(P + "investigations.py", title="Investigations", icon=":material/policy:", url_path="investigations"),
        st.Page(P + "operations.py", title="Operational efficiency", icon=":material/speed:", url_path="operations"),
        st.Page(P + "ai_automation.py", title="AI automation", icon=":material/hub:", url_path="ai-automation"),
        st.Page(P + "ask_agents.py", title="Ask the agents", icon=":material/forum:", url_path="ask-agents"),
        st.Page(P + "human_review.py", title="Human review", icon=":material/how_to_reg:", url_path="human-review"),
    ],
    "Govern": [
        st.Page(P + "data_architecture.py", title="Data architecture", icon=":material/schema:",
                url_path="data-architecture"),
    ],
}
page = st.navigation(PAGES)

# Apple-style visual layer (radius, shadow, glass, focus ring) on the theme tokens; requested CSS, see theme.css.
st.html(f"<style>{THEME_CSS}</style>")

# Which global filters each page applies. Filters a page does not apply are hidden and passed as "all".
APPLIES = {
    "overview": {"seller", "cats", "vtypes", "risk"},
    "seller-risk": {"seller", "cats", "vtypes", "risk"},
    "product-compliance": {"seller", "cats", "vtypes", "risk"},
    "investigations": {"seller", "cats", "vtypes", "risk", "inv_status", "teams"},
    "operations": {"teams"},
    "ai-automation": {"teams"},
    "ask-agents": set(),
    "human-review": set(),
    "data-architecture": {"cats", "vtypes", "risk"},
}
RISK = ["low", "medium", "high", "critical"]
FILTER_KEYS = ("period", "custom", "seller", "cats", "vtypes", "risk", "inv_status", "teams")

try:
    opts = options()
except DataUnavailable:
    opts = None


def _reset() -> None:
    for k in FILTER_KEYS:
        st.session_state.pop(k, None)
        if k in st.query_params:
            del st.query_params[k]


with st.sidebar:
    st.badge("Fictional simulation", icon=":material/science:", color="gray",
             help="Synthetic data. Policies, teams and thresholds are fictional and do not describe any real platform.")
    if opts is None:
        st.error("Database unavailable", icon=":material/cloud_off:")
        f = None
    else:
        as_of, data_start = opts["as_of"], opts["data_start"]
        applies = APPLIES.get(page.url_path or "overview", set())
        preset = st.segmented_control("Period", list(PRESETS), default="90D", required=True, key="period",
                                      bind="query-params", help=f"Data date {as_of:%d %b %Y}. Periods end there.")
        custom = None
        if preset == "Custom":
            rng = st.date_input("Dates", value=(as_of.replace(day=1), as_of), min_value=data_start, max_value=as_of,
                                key="custom")
            if isinstance(rng, (tuple, list)) and len(rng) == 2:
                custom = (rng[0], rng[1])
        start, end = window(preset or "90D", as_of, data_start, custom)

        seller = None
        if "seller" in applies:
            raw = (st.text_input("Seller ID", key="seller", max_chars=6, placeholder="S00025",
                                 help="Focus every chart on one seller.") or "").strip().upper()
            if raw and not SELLER_ID.match(raw):
                st.caption(":material/error: Use a seller ID like S00025")
            elif raw:
                seller = raw

        def multi(key: str, name: str, values: list[str]) -> tuple[str, ...]:
            if key not in applies:
                return ()
            return tuple(st.multiselect(name, values, key=key, format_func=label, bind="query-params",
                                        placeholder="All"))

        cats = multi("cats", "Product category", opts["cats"])
        vtypes = multi("vtypes", "Violation type", opts["vtypes"])
        risk = multi("risk", "Risk category", RISK)
        inv_status = multi("inv_status", "Investigation status", opts["inv_status"])
        teams = multi("teams", "Team", opts["teams"])
        st.button("Reset filters", icon=":material/restart_alt:", on_click=_reset, width="stretch")
        f = Filters(start=start, end=end, preset=preset or "90D", seller=seller, cats=cats, vtypes=vtypes, risk=risk,
                    inv_status=inv_status, teams=teams, as_of=as_of)
        st.caption(f"Data date {as_of:%d %b %Y} · batch {opts['etl_batch_id']}")

if f is None:
    st.error("The read-only database did not answer. Retry in a moment.", title="Data unavailable",
             icon=":material/cloud_off:")
    st.stop()

st.session_state["filters"] = f
ui.reset_keys()
page.run()

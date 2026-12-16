"""Dashboard tests (Phase 7).

Offline: formatting and delta rules, filters, the SQL registry, the semantic-layer allow-list, the column profiler,
and every page rendering its error state when the database is unavailable (AppTest, no database).
Live (opt-in, GOV_LIVE_TESTS=1): known totals - dashboard KPIs against independent SQL on the read-only role.
"""
from __future__ import annotations

import os
import re
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from dashboard.filters import Filters, window
from dashboard.metrics import semantic
from dashboard.metrics.catalog import METRICS, THRESHOLDS
from dashboard.metrics.logic import (
    Delta,
    age_bucket,
    alerts,
    compact,
    delta,
    label,
    partial_flags,
    pct,
)
from dashboard.queries import sql
from dashboard.queries.profile import profile_query

ROOT = Path(__file__).resolve().parents[1]
AS_OF = date(2026, 12, 12)
F90 = Filters(date(2026, 9, 14), AS_OF, "90D")


# ---- formatting -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("n, out", [(999, "999"), (12_345, "12.3K"), (999_999, "999.9K"), (1_000_000, "1M"),
                                    (1_999_999, "1.9M"), (-12_345, "-12.3K"), (None, "—"), (float("nan"), "—")])
def test_compact_truncates(n, out):
    assert compact(n) == out


@pytest.mark.parametrize("x, out", [(0.9595, "95.9%"), (0.0004, "<0.1%"), (0, "0.0%"), (1, "100.0%"), (None, "—")])
def test_pct_truncates(x, out):
    assert pct(x) == out


def test_label_sentence_case_and_acronyms():
    assert label("ip_infringement") == "IP infringement"
    assert label("misleading_description") == "Misleading description"
    assert label(None) == "—"


# ---- deltas -----------------------------------------------------------------------------------------------------

def test_delta_rate_in_points():
    assert delta(0.30, 0.25, "pct", "vs prev 90D") == Delta("+5.0 pp", "vs prev 90D")


def test_delta_tiny_base_is_neutral():
    d = delta(4, 1, "count", "vs prev 90D")
    assert d.neutral and d.value == "was 1"


def test_delta_zero_prev_is_neutral():
    assert delta(3.0, 0, "hours", "x").neutral


def test_delta_relative_change():
    assert delta(150, 100, "count", "x").value == "+50.0%"


def test_delta_missing_is_empty():
    assert delta(None, 10, "count", "x").value is None


def test_lower_is_better_metrics_invert_colour():
    assert METRICS["false_positive_rate"].delta_color == "inverse"
    assert METRICS["investigation_sla"].delta_color == "normal"


# ---- periods, buckets, alerts -----------------------------------------------------------------------------------

def test_partial_flags_mark_cut_buckets():
    weeks = [date(2026, 9, 14), date(2026, 9, 21), date(2026, 12, 7)]
    assert partial_flags(weeks, "week", date(2026, 9, 14), AS_OF) == [False, False, True]


@pytest.mark.parametrize("days, out", [(0, "0-1 d"), (3, "2-3 d"), (7, "4-7 d"), (30, "15-30 d"), (400, "30+ d")])
def test_age_bucket(days, out):
    assert age_bucket(days) == out


def test_alerts_fire_and_sort_critical_first():
    k = {"p1_sellers": 405, "inv_met": 70, "inv_breached": 30, "aged_inv": 5, "hitl_pending": 0,
         "ops_errors": 1, "ops_events": 100}
    by_type = pd.DataFrame({"violation_type": ["counterfeit", "fake_reviews"], "violations": [130, 12],
                            "violations_prev": [100, 4]})
    out = alerts(k, by_type, {"reversed": 30, "resolved": 100})
    titles = [a.title for a in out]
    assert titles[:2] == ["P1 sellers", "Investigation SLA"]
    assert "Counterfeit violations" in titles  # +30% on base 100
    assert "Fake reviews violations" not in titles  # base below violation_growth_min_base
    assert "Appeal reversal" in titles and "Operational error rate" not in titles
    assert all(a.page in {"seller-risk", "investigations", "operations", "human-review", "product-compliance"}
               for a in out)


def test_alerts_quiet_when_healthy():
    k = {"p1_sellers": 0, "inv_met": 99, "inv_breached": 1, "aged_inv": 0, "hitl_pending": 0,
         "ops_errors": 1, "ops_events": 100}
    assert alerts(k, pd.DataFrame(), {"reversed": 1, "resolved": 100}) == []
    assert THRESHOLDS["investigation_sla_min"] == 0.85


# ---- filters ----------------------------------------------------------------------------------------------------

def test_filter_params_bind_lists_and_windows():
    f = Filters(date(2026, 9, 14), AS_OF, "90D", seller="S00025", vtypes=("counterfeit",))
    p = f.params()
    assert p["end"] == date(2026, 12, 13) and p["pend"] == f.start
    assert (p["start"] - p["pstart"]).days == 90
    assert p["vtypes"] == ["counterfeit"] and p["cats"] is None and p["seller"] == "S00025"
    assert f.grain == "week" and f.comparable


@pytest.mark.parametrize("bad", ["S1", "s00025", "S00025;drop", "' or 1=1 --"])
def test_filter_rejects_bad_seller(bad):
    with pytest.raises(ValueError):
        Filters(date(2026, 1, 1), AS_OF, seller=bad)


def test_filter_rejects_reversed_window():
    with pytest.raises(ValueError):
        Filters(AS_OF, date(2026, 1, 1))


def test_window_presets_clamp_to_data():
    start = date(2025, 1, 1)
    assert window("90D", AS_OF, start) == (date(2026, 9, 14), AS_OF)
    assert window("All", AS_OF, start) == (start, AS_OF)
    assert window("YTD", AS_OF, start) == (date(2026, 1, 1), AS_OF)
    assert window("Custom", AS_OF, start, (date(2024, 1, 1), date(2030, 1, 1))) == (start, AS_OF)
    assert not Filters(start, AS_OF, "All").comparable


# ---- SQL registry -----------------------------------------------------------------------------------------------

ALLOWED_PARAMS = set(F90.params()) | {"sid", "country", "category", "investigator", "error_type", "execution_id"}


def test_queries_are_fixed_strings_with_known_params():
    assert len(sql.QUERIES) >= 50
    for name, q in sql.QUERIES.items():
        assert isinstance(q, str) and not name.startswith("_")
        used = set(re.findall(r"%\((\w+)\)s", q))
        assert used <= ALLOWED_PARAMS, (name, used - ALLOWED_PARAMS)
        assert not re.search(r"\b(insert|update|delete|drop|alter|truncate|grant|create)\b\s", q, re.I), name


def test_semantic_build_allow_list():
    q = semantic.build("violations", "violations", "violation_type")
    assert "limit 500" in q and "%(start)s" in q
    for args in [("nope", "violations", "month"), ("violations", "nope", "month"),
                 ("violations", "violations", "1; drop table x")]:
        with pytest.raises(KeyError):
            semantic.build(*args)


def test_every_semantic_combination_builds():
    for name, b in semantic.BASES.items():
        for m in b.metrics:
            for d in b.dims:
                assert set(re.findall(r"%\((\w+)\)s", semantic.build(name, m, d))) <= ALLOWED_PARAMS


def test_profile_query_quotes_identifiers():
    from psycopg2 import sql as psql
    q = profile_query('violations"; drop', [("a b", "text"), ("n", "integer")])
    assert isinstance(q, psql.Composed)
    idents = []

    def walk(c):
        for part in getattr(c, "seq", []):
            if isinstance(part, psql.Identifier):
                idents.extend(part.strings)
            walk(part)
    walk(q)
    assert 'violations"; drop' in idents and "a b" in idents  # untrusted names travel only as quoted identifiers


# ---- pages render an error state without a database ---------------------------------------------------------------

PAGES = ["overview", "seller_risk", "product_compliance", "investigations", "operations", "ai_automation",
         "human_review",
         "data_architecture"]


@pytest.mark.parametrize("page", PAGES)
def test_page_shows_error_when_database_unavailable(page, monkeypatch):
    from streamlit.testing.v1 import AppTest

    from dashboard.queries import loaders, review_api

    def down(name, params):
        raise loaders.DataUnavailable("query failed")

    def api_down(*a, **k):
        raise review_api.ReviewUnavailable("the Governance API did not answer")

    monkeypatch.setattr(loaders, "run", down)
    monkeypatch.setattr(review_api, "_call", api_down)  # keep the test hermetic even when the API is running
    loaders._cached.clear()
    at = AppTest.from_file(str(ROOT / "dashboard" / "app_pages" / f"{page}.py"), default_timeout=30)
    at.session_state["filters"] = F90
    at.run()
    assert not at.exception, at.exception
    assert at.error, f"{page}: no error element shown"
    assert "did not answer" in at.error[0].value


# ---- live known totals (opt-in) ---------------------------------------------------------------------------------

live = pytest.mark.skipif(os.getenv("GOV_LIVE_TESTS") != "1", reason="set GOV_LIVE_TESTS=1 to run against Supabase")


@pytest.fixture(scope="module")
def ro():
    from src.db.conn import connect
    con = connect("SUPABASE_DB_READONLY_URL", readonly=True)
    yield con
    con.close()


def _one(con, q, params=None):
    with con.cursor() as cur:
        cur.execute(q, params)
        return cur.fetchone()[0]


@live
def test_known_totals_all_time(ro):
    from dashboard.queries.loaders import run
    f = Filters(date(2025, 1, 1), AS_OF, "All")
    k = run("OVERVIEW_KPIS", f.params()).iloc[0]
    assert k["sellers"] == _one(ro, "select count(*) from governance.sellers")
    assert k["products"] == _one(ro, "select count(*) from governance.products")
    assert k["txn"] == _one(ro, "select count(*) from governance.transactions where transaction_date >= %s "
                                "and transaction_date < %s", (date(2025, 1, 1), date(2026, 12, 13)))
    assert k["viol"] == _one(ro, "select count(*) from governance.violations where violation_date >= %s "
                                 "and violation_date < %s", (date(2025, 1, 1), date(2026, 12, 13)))
    assert k["high_risk"] == _one(ro, "select count(*) from governance.risk_scores "
                                      "where rule_category in ('high','critical')")
    assert k["p1_sellers"] == _one(ro, "select count(*) from governance.risk_scores where review_priority = 'P1'")
    assert k["open_inv"] == _one(ro, "select count(*) from governance.investigations "
                                     "where investigation_status <> 'closed' and investigation_start < %s",
                                 (date(2026, 12, 13),))


@live
def test_known_totals_window_and_filter(ro):
    from dashboard.queries.loaders import run
    f = Filters(date(2026, 9, 14), AS_OF, "90D", vtypes=("counterfeit",))
    k = run("OVERVIEW_KPIS", f.params()).iloc[0]
    assert k["viol"] == _one(ro, "select count(*) from governance.violations where violation_type = 'counterfeit' "
                                 "and violation_date >= %s and violation_date < %s", (date(2026, 9, 14), date(2026, 12, 13)))


def test_static_table_escapes_formats_and_centres_titles():
    import numpy as np
    import pandas as pd
    import streamlit as st

    from dashboard.components.ui import aligned, static_table
    df = pd.DataFrame({"name": ["<script>x</script>", "y" * 50], "n": np.array([1200, 3]), "rate": [0.25, np.nan],
                       "ok": [True, False], "when": pd.to_datetime(["2026-12-03 09:05", "2026-01-12 14:00"]),
                       "hidden": [1, 2]})
    cfg = aligned(df, {"name": "Name", "hidden": None,
                       "rate": st.column_config.ProgressColumn("Rate", min_value=0.0, max_value=1.0, format="percent"),
                       "ok": st.column_config.CheckboxColumn("OK"),
                       "when": st.column_config.DatetimeColumn("When", format="D MMM YYYY HH:mm")})
    out = static_table(df, cfg, alt="a & b", height=200)
    assert "<script>" not in out and "&lt;script&gt;" in out
    assert "<th>Name</th>" in out and "hidden" not in out.lower().replace("tt-", "")
    assert "1,200" in out and "25%" in out and "3 Dec 2026 09:05" in out and "12 Jan 2026 14:00" in out
    assert 'title="' + "y" * 50 + '"' in out  # long text: full value on hover
    assert "max-height:200px" in out and "a &amp; b" in out


def test_selectable_table_event_works_with_selected_row():
    import pandas as pd

    from dashboard.components.ui import _Picked, selected_row
    df = pd.DataFrame({"seller_id": ["S1", "S2"]})
    assert selected_row(_Picked([1]), df) == {"seller_id": "S2"}
    assert selected_row(_Picked([]), df) is None
    assert selected_row(_Picked([5]), df) is None  # stale position after the filters shrink the table


def test_chart_axes_read_precisely():
    """Numeric-looking bar categories stay categories, log axes show full 1-2-5 ticks, long heatmap labels wrap."""
    import plotly.graph_objects as go

    from dashboard.components import charts as ch

    rep = pd.DataFrame({"bucket": ["1", "2", "3-4", "5-9", "10+"], "sellers": [2494, 1143, 740, 584, 488]})
    fig = ch.bar_h(rep, "bucket", "sellers", sort=False, labels=False)
    assert fig.layout.yaxis.type == "category"
    assert list(fig.data[0].y) == ["10+", "5-9", "3-4", "2", "1"]  # every bucket on the axis, none dropped

    fig = ch.log_axis(go.Figure(go.Scatter(x=[3, 150], y=[1, 2])), "x", "min")
    assert fig.layout.xaxis.type == "log" and fig.layout.xaxis.tickangle == 0
    assert list(fig.layout.xaxis.ticktext[:6]) == ["0.5", "1", "2", "5", "10", "20"]

    assert ch.wrap("Beauty & Personal Care") == "Beauty &<br>Personal Care"
    assert ch.wrap("Electronics") == "Electronics" and ch.wrap("IDN") == "IDN"
    pivot = pd.DataFrame([[1, 2]], index=["counterfeit"], columns=["Beauty & Personal Care", "Fashion"])
    fig = ch.heatmap(pivot)
    assert list(fig.layout.xaxis.ticktext) == ["Beauty &<br>Personal Care", "Fashion"]
    assert fig.layout.paper_bgcolor == "rgba(0,0,0,0)"  # charts sit on the card, not in a box of their own



def test_pages_only_call_existing_ui_and_chart_helpers():
    """Every ui.<name> / ch.<name> a Streamlit page calls exists (a missing ui.table once crashed Data architecture)."""
    from dashboard.components import charts, ui
    root = Path(__file__).resolve().parents[1] / "dashboard"
    files = [root / "app.py", *sorted((root / "app_pages").glob("*.py"))]
    missing = []
    for f in files:
        src = f.read_text(encoding="utf-8")
        for mod, name in re.findall(r"\b(ui|ch)\.([A-Za-z_]\w*)", src):
            if not hasattr(ui if mod == "ui" else charts, name):
                missing.append(f"{f.name}: {mod}.{name}")
    assert not missing, missing

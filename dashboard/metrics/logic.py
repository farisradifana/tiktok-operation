"""Business logic and number formatting. Pure functions: no Streamlit, no database, unit-tested.

Formatting rules (docs/DASHBOARD.md): compact values truncate and never round up; "-" style dash for no data,
never a fake 0; "<0.1%" below a tenth of a percent; a delta on a base under 5 reads "was N" instead of a
percentage.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from dashboard.metrics.catalog import THRESHOLDS

NO_DATA = "—"
TINY_BASE = 5


def ratio(num, den) -> float | None:
    if num is None or den is None or (isinstance(den, float) and math.isnan(den)) or den == 0:
        return None
    return float(num) / float(den)


def _missing(x) -> bool:
    return x is None or (isinstance(x, float) and math.isnan(x))


def compact(n) -> str:
    """12,345 -> 12.3K; 999,999 -> 999.9K (truncated, never rounded up); small numbers exact with separators."""
    if _missing(n):
        return NO_DATA
    n = float(n)
    sign, a = ("-" if n < 0 else ""), abs(n)
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= size * 10 or (a >= size and suffix != "K"):
            v = math.floor(a / size * 10) / 10
            return f"{sign}{v:,.1f}".rstrip("0").rstrip(".") + suffix
    return f"{sign}{a:,.0f}" if a == int(a) else f"{sign}{a:,.1f}"


def pct(x, digits: int = 1) -> str:
    if _missing(x):
        return NO_DATA
    if 0 < abs(x) < 0.001:
        return "<0.1%"
    k = 10 ** digits
    v = math.trunc(round(x * 100 * k, 6)) / k  # truncate toward zero: 95.95% shows 95.9%, never 96.0%
    return f"{v:.{digits}f}%"


def hours(x) -> str:
    return NO_DATA if _missing(x) else (f"{x:.1f} h" if x < 100 else f"{x:,.0f} h")


def minutes(x) -> str:
    if _missing(x):
        return NO_DATA
    return f"{x:.1f} min" if x < 120 else f"{x / 60:.1f} h"


def millis(x) -> str:
    if _missing(x):
        return NO_DATA
    return f"{x:,.0f} ms" if x < 1000 else f"{x / 1000:.1f} s"


FORMATS = {"count": compact, "pct": pct, "hours": hours, "minutes": minutes, "ms": millis, "score": lambda x: NO_DATA
           if _missing(x) else f"{x:.0f}"}


def fmt(value, unit: str) -> str:
    return FORMATS[unit](value)


@dataclass(frozen=True)
class Delta:
    value: str | float | None  # passed to st.metric(delta=...)
    note: str  # passed to st.metric(delta_description=...)
    neutral: bool = False  # True: grey, no arrow (tiny base or no comparison)


def delta(cur, prev, unit: str, label: str) -> Delta:
    """Change against the comparison window. Counts: relative %; rates: percentage points; durations: relative %."""
    if _missing(cur) or _missing(prev):
        return Delta(None, "")
    if unit == "pct":
        d = (cur - prev) * 100
        return Delta(0 if abs(d) < 0.05 else f"{d:+.1f} pp", label)
    if unit == "count" and prev < TINY_BASE:
        return Delta(f"was {compact(prev)}", "", True)
    if prev == 0:
        return Delta(f"was {fmt(prev, unit)}", "", True)
    d = (cur - prev) / prev * 100
    return Delta(0 if abs(d) < 0.05 else f"{d:+.1f}%", label)


# ---- periods ---------------------------------------------------------------------------------------------------

def period_end(start: date, grain: str) -> date:
    """Last day of the bucket that starts at `start`."""
    if grain == "week":
        return start + timedelta(days=6)
    nxt = date(start.year + (start.month == 12), start.month % 12 + 1, 1)
    return nxt - timedelta(days=1)


def partial_flags(periods, grain: str, first: date, last: date) -> list[bool]:
    """True for a bucket that the filter window cuts at either end (drawn lighter/dashed, flagged in tooltips)."""
    out = []
    for p in periods:
        p = pd.Timestamp(p).date()
        out.append(p < first or period_end(p, grain) > last)
    return out


AGE_BUCKETS = [(0, 1, "0-1 d"), (2, 3, "2-3 d"), (4, 7, "4-7 d"), (8, 14, "8-14 d"), (15, 30, "15-30 d"), (31, 10**6, "30+ d")]


def age_bucket(days: int) -> str:
    for lo, hi, label in AGE_BUCKETS:
        if lo <= days <= hi:
            return label
    return AGE_BUCKETS[0][2]


# ---- alerts ----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Alert:
    level: str  # critical | warning
    title: str
    value: str
    rule: str
    page: str  # url_path of the page that holds the action
    action: str


def alerts(k: dict, by_type: pd.DataFrame, appeals: dict) -> list[Alert]:
    """Evaluate the problem rules (catalog.THRESHOLDS) on the overview numbers. Most severe first."""
    t, out = THRESHOLDS, []
    if (k.get("p1_sellers") or 0) > t["p1_sellers_max"]:
        out.append(Alert("critical", "P1 sellers", compact(k["p1_sellers"]), "review priority P1",
                         "seller-risk", "Review sellers"))
    sla = ratio(k.get("inv_met"), (k.get("inv_met") or 0) + (k.get("inv_breached") or 0))
    if sla is not None and sla < t["investigation_sla_min"]:
        out.append(Alert("critical", "Investigation SLA", pct(sla), f"below {pct(t['investigation_sla_min'], 0)}",
                         "investigations", "Open bottlenecks"))
    if (k.get("aged_inv") or 0) > t["aged_investigations_max"]:
        out.append(Alert("warning", "Investigations older than 7 d", compact(k["aged_inv"]), "open > 7 days",
                         "investigations", "Open case aging"))
    if (k.get("hitl_pending") or 0) > t["hitl_pending_max"]:
        out.append(Alert("warning", "AI recommendations waiting", compact(k["hitl_pending"]), "pending human review",
                         "human-review", "Open review queue"))
    rev = ratio(appeals.get("reversed"), appeals.get("resolved"))
    if rev is not None and (appeals.get("resolved") or 0) >= TINY_BASE and rev > t["reversal_rate_max"]:
        out.append(Alert("warning", "Appeal reversal", pct(rev), f"above {pct(t['reversal_rate_max'], 0)}",
                         "investigations", "Open outcomes"))
    err = ratio(k.get("ops_errors"), k.get("ops_events"))
    if err is not None and err > t["ops_error_rate_max"]:
        out.append(Alert("warning", "Operational error rate", pct(err), f"above {pct(t['ops_error_rate_max'], 0)}",
                         "operations", "Open root causes"))
    if by_type is not None and not by_type.empty:
        for r in by_type.itertuples():
            if r.violations_prev >= t["violation_growth_min_base"]:
                g = (r.violations - r.violations_prev) / r.violations_prev
                if g > t["violation_growth_max"]:
                    out.append(Alert("warning", f"{label(r.violation_type)} violations", f"{g * 100:+.0f}%",
                                     f"growth above {pct(t['violation_growth_max'], 0)}", "product-compliance",
                                     "Open categories"))
    return sorted(out, key=lambda a: a.level != "critical")


# ---- labels ----------------------------------------------------------------------------------------------------

# ISO 3166-1 alpha-3 codes for the simulated seller countries; short column labels where space is tight.
COUNTRY_CODES = {"Indonesia": "IDN", "Malaysia": "MYS", "Philippines": "PHL", "Singapore": "SGP", "Thailand": "THA",
                 "Vietnam": "VNM", "Unknown": "UNK"}


def country_order(countries) -> list:
    """Countries A-Z by name with 'Unknown' (or missing) last."""
    names = [c for c in countries]
    return sorted(names, key=lambda c: (_missing(c) or str(c).lower() == "unknown", str(c)))


def country_code(name) -> str:
    """ISO alpha-3 code for a country name; unmapped names keep their own text."""
    if _missing(name):
        return "UNK"
    return COUNTRY_CODES.get(str(name), str(name))


def label(code) -> str:
    """snake_case code -> 'Sentence case' label for axes and legends."""
    if _missing(code):
        return NO_DATA
    words = [ACRONYMS.get(w, w) for w in str(code).replace("_", " ").split(" ")]
    s = " ".join(words)
    return s[:1].upper() + s[1:]


ACRONYMS = {"ip": "IP", "ml": "ML", "sla": "SLA", "kyc": "KYC", "gmv": "GMV", "hitl": "HITL", "pr": "PR",
            "auc": "AUC", "roc": "ROC", "ai": "AI", "id": "ID"}

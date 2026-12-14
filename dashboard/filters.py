"""Global filters: one immutable value per rerun, turned into bound SQL parameters.

Periods are relative to the data date (analytics_settings.as_of), not the wall clock, so the simulated
dataset always shows a full window. The comparison window has the same length and ends where the
current one starts. The year-ago window is used only for the manual-processing-reduction KPI.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

SELLER_ID = re.compile(r"^S\d{5}$")
PRESETS = {"30D": 30, "90D": 90, "6M": 182, "12M": 365, "YTD": None, "All": None, "Custom": None}


@dataclass(frozen=True)
class Filters:
    start: date
    end: date  # inclusive
    preset: str = "90D"
    seller: str | None = None
    cats: tuple[str, ...] = ()
    vtypes: tuple[str, ...] = ()
    risk: tuple[str, ...] = ()
    inv_status: tuple[str, ...] = ()
    teams: tuple[str, ...] = ()
    as_of: date | None = field(default=None, compare=False)

    def __post_init__(self):
        if self.end < self.start:
            raise ValueError("end before start")
        if self.seller is not None and not SELLER_ID.match(self.seller):
            raise ValueError("seller id must look like S00025")

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def grain(self) -> str:
        """Week buckets for short windows, month buckets otherwise."""
        return "week" if self.days <= 120 else "month"

    @property
    def comparable(self) -> bool:
        """False for "All": there is no earlier data to compare with."""
        return self.preset != "All"

    @property
    def compare_label(self) -> str:
        return f"vs prev {self.preset}" if self.preset not in ("Custom", "All", "YTD") else f"vs prev {self.days}d"

    def params(self) -> dict:
        """Bound parameters shared by every query. Empty multi-selects mean 'all' and travel as NULL."""
        prev_start = self.start - timedelta(days=self.days)
        return {
            "start": self.start, "end": self.end + timedelta(days=1), "last": self.end,
            "pstart": prev_start, "pend": self.start,
            "ystart": self.start - timedelta(days=364), "yend": self.end + timedelta(days=1) - timedelta(days=364),
            "grain": self.grain, "seller": self.seller,
            "cats": list(self.cats) or None, "vtypes": list(self.vtypes) or None, "risk": list(self.risk) or None,
            "inv_status": list(self.inv_status) or None, "teams": list(self.teams) or None,
        }

    def active(self) -> list[str]:
        """Short labels of the filters that narrow the data, for the page caption."""
        out = []
        if self.seller:
            out.append(self.seller)
        for name, vals in (("category", self.cats), ("type", self.vtypes), ("risk", self.risk),
                           ("status", self.inv_status), ("team", self.teams)):
            if vals:
                out.append(f"{len(vals)} {name}" if len(vals) > 1 else vals[0])
        return out


def window(preset: str, as_of: date, data_start: date, custom: tuple[date, date] | None = None) -> tuple[date, date]:
    """Resolve a period preset to an inclusive (start, end) inside the data range."""
    if preset == "Custom" and custom:
        start, end = custom
    elif preset == "All":
        start, end = data_start, as_of
    elif preset == "YTD":
        start, end = date(as_of.year, 1, 1), as_of
    else:
        start, end = as_of - timedelta(days=PRESETS.get(preset, 90) - 1), as_of
    start, end = max(start, data_start), min(end, as_of)
    return (start, end) if start <= end else (end, end)

"""Controlled data-quality noise. Every injection is counted so the ETL can be checked against it."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

CATEGORY_VARIANTS = {
    "Fashion": ["fashion", "FASHION", "Fashion ", "Apparel & Fashion"],
    "Beauty & Personal Care": ["Beauty", "beauty & personal care", "BEAUTY_PERSONAL_CARE", "Beauty and Personal Care"],
    "Electronics": ["electronics", "ELECTRONICS", "Electronic"],
    "Home & Living": ["Home and Living", "home & living", "HOME_LIVING"],
    "Health & Supplements": ["Health", "health & supplements", "HEALTH_SUPPLEMENTS"],
    "Food & Beverage": ["F&B", "Food and Beverage", "food & beverage"],
    "Toys & Hobbies": ["Toys", "toys & hobbies", "TOYS_HOBBIES"],
    "Sports & Outdoor": ["Sports", "sports & outdoor", "Sport & Outdoor"],
    "Mother & Baby": ["Mom & Baby", "mother & baby", "MOTHER_BABY"],
    "Automotive": ["automotive", "AUTOMOTIVE", "Auto"],
}
BAD_DATES = ["2026-02-30", "N/A", "00/00/0000", "TBD", "31/13/2025", "1970-01-01"]


@dataclass
class NoiseLog:
    """Per-file record of injected noise, written to data/generator_manifest.json (not to raw-data)."""
    files: dict[str, Counter] = field(default_factory=dict)

    def add(self, file: str, kind: str, k: int) -> None:
        self.files.setdefault(file, Counter())[kind] += int(k)

    def as_dict(self) -> dict:
        return {f: dict(c) for f, c in self.files.items()}


def fmt_dates(values: pd.Series, style: str) -> pd.Series:
    s = pd.to_datetime(values)
    out = {
        "iso_date": lambda: s.dt.strftime("%Y-%m-%d"),
        "iso_dt": lambda: s.dt.strftime("%Y-%m-%dT%H:%M:%S"),
        "iso_space": lambda: s.dt.strftime("%Y-%m-%d %H:%M:%S"),
        "dmy": lambda: s.dt.strftime("%d/%m/%Y"),
        "dmy_hm": lambda: s.dt.strftime("%d/%m/%Y %H:%M"),
        "mdy": lambda: s.dt.strftime("%m/%d/%Y"),
        "text": lambda: s.dt.strftime("%b %d, %Y"),
        # unit-safe: datetime64 resolution may be s/us/ns, so never cast to int64 directly
        "epoch": lambda: ((s - pd.Timestamp("1970-01-01")) // pd.Timedelta(seconds=1)).astype("Int64").astype(str),
        "epoch_ms": lambda: ((s - pd.Timestamp("1970-01-01")) // pd.Timedelta(milliseconds=1)).astype("Int64").astype(str),
    }[style]()
    return out.where(s.notna(), "")


def mix_dates(values: pd.Series, main: str, rng, alt_rate: float = 0.0, alts=("dmy", "text")) -> pd.Series:
    out = fmt_dates(values, main)
    if alt_rate > 0:
        m = rng.random(len(out)) < alt_rate
        for i, st in enumerate(alts):
            sub = m & (rng.integers(0, len(alts), len(out)) == i)
            if sub.any():
                out[sub] = fmt_dates(values[sub], st)
    return out


def bad_dates(df: pd.DataFrame, col: str, rate: float, rng, log: NoiseLog, file: str) -> pd.DataFrame:
    m = (rng.random(len(df)) < rate) & df[col].astype(str).ne("")
    df.loc[m, col] = rng.choice(BAD_DATES, size=m.sum())
    log.add(file, f"invalid_date:{col}", m.sum())
    return df


def missing(df: pd.DataFrame, cols: list[str], rate: float, rng, log: NoiseLog, file: str) -> pd.DataFrame:
    for c in cols:
        m = rng.random(len(df)) < rate
        df[c] = df[c].astype(object)
        df.loc[m, c] = None
        log.add(file, f"missing:{c}", m.sum())
    return df


def category_variants(s: pd.Series, rate: float, rng) -> pd.Series:
    s = s.astype(object).copy()
    m = rng.random(len(s)) < rate
    s[m] = [CATEGORY_VARIANTS.get(v, [v])[rng.integers(len(CATEGORY_VARIANTS.get(v, [v])))] for v in s[m]]
    return s


def duplicates(df: pd.DataFrame, rate: float, rng, log: NoiseLog, file: str, near_cols: list[str] | None = None) -> pd.DataFrame:
    """Append exact duplicates and near-duplicates (same key, cosmetic changes in near_cols)."""
    k = int(round(len(df) * rate))
    if k == 0:
        return df
    dup = df.sample(n=k, random_state=int(rng.integers(1 << 31))).copy()
    near = rng.random(k) < 0.5
    if near_cols:
        for c in near_cols:
            vals = dup.loc[near, c].astype(str)
            dup.loc[near, c] = np.where(rng.random(near.sum()) < 0.5, vals.str.upper(), " " + vals + " ")
    log.add(file, "duplicate_exact", int((~near).sum()) if near_cols else k)
    if near_cols:
        log.add(file, "duplicate_near", int(near.sum()))
    out = pd.concat([df, dup], ignore_index=True)
    return out.sample(frac=1.0, random_state=int(rng.integers(1 << 31))).reset_index(drop=True)


def orphans(df: pd.DataFrame, col: str, prefix: str, width: int, rate: float, rng, log: NoiseLog, file: str) -> pd.DataFrame:
    m = rng.random(len(df)) < rate
    df.loc[m, col] = [f"{prefix}{x:0{width}d}" for x in rng.integers(10 ** (width - 1) * 9, 10**width - 1, m.sum())]
    log.add(file, f"orphan_fk:{col}", m.sum())
    return df


def id_variants(s: pd.Series, rate: float, rng) -> pd.Series:
    """S00025 -> s-00025 / S-00025 / ' S00025' (inconsistent naming conventions)."""
    s = s.astype(object).copy()
    m = rng.random(len(s)) < rate
    forms = [lambda x: x[0].lower() + "-" + x[1:], lambda x: x[0] + "-" + x[1:], lambda x: " " + x + " "]
    s[m] = [forms[rng.integers(3)](v) for v in s[m]]
    return s


def money(values: pd.Series, style: str) -> pd.Series:
    v = pd.to_numeric(values)
    if style == "usd_symbol":
        return v.map(lambda x: "" if pd.isna(x) else f"${x:,.2f}")
    if style == "usd_code":
        return v.map(lambda x: "" if pd.isna(x) else f"USD {x:.2f}")
    if style == "comma_decimal":
        return v.map(lambda x: "" if pd.isna(x) else f"{x:.2f}".replace(".", ","))
    return v.round(2)

"""Vectorised value normalisers: IDs, dates, money, categories, enums, text."""
from __future__ import annotations

import datetime as dt
import re

import numpy as np
import pandas as pd

CANONICAL_CATEGORIES = [
    "Fashion", "Beauty & Personal Care", "Electronics", "Home & Living", "Health & Supplements",
    "Food & Beverage", "Toys & Hobbies", "Sports & Outdoor", "Mother & Baby", "Automotive",
]
# aliases seen in source systems (keys are already passed through _cat_key)
_CATEGORY_ALIASES = {
    "apparel & fashion": "Fashion", "beauty": "Beauty & Personal Care", "electronic": "Electronics",
    "health": "Health & Supplements", "f&b": "Food & Beverage", "toys": "Toys & Hobbies", "sports": "Sports & Outdoor",
    "sport & outdoor": "Sports & Outdoor", "mom & baby": "Mother & Baby", "auto": "Automotive",
    "beauty personal care": "Beauty & Personal Care", "home living": "Home & Living", "health supplements": "Health & Supplements",
    "toys hobbies": "Toys & Hobbies", "mother baby": "Mother & Baby",
}
ID_PATTERNS = {
    "seller": r"^S\d{5}$", "product": r"^P\d{6}$", "transaction": r"^T\d{7}$", "violation": r"^V\d{6}$",
    "investigation": r"^INV\d{6}$", "enforcement": r"^ENF\d{6}$", "appeal": r"^APL\d{5}$", "event": r"^E\d{7}$",
    "investigator": r"^R\d{3}$",
}
# "none" is NOT a null token: it is a real enum value (refund_status, error_type, decision_channel)
NULL_TOKENS = {"", "nan", "null", "n/a", "na", "-", "—", "nat"}


def blank_to_na(s: pd.Series) -> pd.Series:
    s = s.astype(object)
    txt = s.astype(str).str.strip()
    return s.where(~(s.isna() | txt.str.lower().isin(NULL_TOKENS)), None)


def norm_text(s: pd.Series) -> pd.Series:
    s = blank_to_na(s)
    return s.map(lambda x: None if x is None else re.sub(r"\s+", " ", str(x)).strip())


def norm_id(s: pd.Series) -> pd.Series:
    """' s-00025 ' -> 'S00025'. Leaves format validation to the schema."""
    s = blank_to_na(s)
    return s.map(lambda x: None if x is None else re.sub(r"[\s\-_]", "", str(x)).upper())


def norm_enum(s: pd.Series) -> pd.Series:
    """'MISLEADING DESCRIPTION ' / 'Misleading Description' -> 'misleading_description'."""
    s = blank_to_na(s)
    return s.map(lambda x: None if x is None else re.sub(r"[\s\-]+", "_", str(x).strip().lower()))


def _cat_key(x: str) -> str:
    k = str(x).strip().lower().replace("_", " ")
    k = re.sub(r"\band\b", "&", k)
    return re.sub(r"\s+", " ", k).strip()


_CAT_LOOKUP = {_cat_key(c): c for c in CANONICAL_CATEGORIES} | {_cat_key(k): v for k, v in _CATEGORY_ALIASES.items()}


def norm_category(s: pd.Series) -> tuple[pd.Series, pd.Series]:
    """Returns (canonical category or None, unmapped mask)."""
    s = blank_to_na(s)
    out = s.map(lambda x: None if x is None else _CAT_LOOKUP.get(_cat_key(x)))
    return out, s.notna() & out.isna()


def parse_money(s: pd.Series) -> tuple[pd.Series, pd.Series]:
    """'$1,234.50' / 'USD 12.50' / '12,50' / 12.5 -> float. Returns (values, unparseable mask)."""
    s = blank_to_na(s)
    txt = s.map(lambda x: None if x is None else str(x).strip())
    txt = txt.str.replace(r"(?i)usd|\$|\s", "", regex=True)
    comma_dec = txt.str.fullmatch(r"-?\d+,\d{1,2}", na=False)
    txt = txt.where(~comma_dec, txt.str.replace(",", ".", regex=False))
    txt = txt.where(comma_dec, txt.str.replace(",", "", regex=False))
    val = pd.to_numeric(txt, errors="coerce")
    return val, s.notna() & val.isna()


_RE_EPOCH_MS = r"^\d{13}$"
_RE_EPOCH_S = r"^\d{9,10}$"
_RE_ISO = r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?(Z|[+-]\d{2}:?\d{2})?$"
_RE_SLASH = r"^\d{1,2}/\d{1,2}/\d{4}( \d{1,2}:\d{2}(:\d{2})?)?$"
_RE_MON_D_Y = r"^[A-Za-z]{3} \d{1,2}, \d{4}$"
_RE_D_MON_Y = r"^\d{1,2} [A-Za-z]{3} \d{4}$"
_RE_RFC = r"^[A-Za-z]{3}, \d{1,2} [A-Za-z]{3} \d{4} \d{2}:\d{2}:\d{2} [+-]\d{4}$"


def parse_dates(s: pd.Series, dayfirst: bool) -> tuple[pd.Series, pd.Series]:
    """Parse a mixed-format date column to naive UTC datetime64[ns].

    dayfirst decides ambiguous slash dates (01/02/2026) for this source; unambiguous ones
    (13/02/2026) are parsed whichever way is valid. Returns (dates, invalid mask) where
    invalid = a non-blank value that could not be parsed.
    """
    s = blank_to_na(s)
    out = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    is_dt = s.map(lambda x: isinstance(x, (dt.datetime, dt.date, pd.Timestamp)))
    if is_dt.any():
        out[is_dt] = pd.to_datetime(s[is_dt].astype(object), errors="coerce")
    txt = s.where(~is_dt).map(lambda x: None if x is None or (isinstance(x, float) and np.isnan(x)) else str(x).strip())

    def take(pattern, conv):
        m = txt.str.match(pattern, na=False) & out.isna()
        if m.any():
            out[m] = conv(txt[m])

    def iso(x):
        return pd.to_datetime(x, format="ISO8601", errors="coerce", utc=True).dt.tz_convert(None)

    take(_RE_EPOCH_MS, lambda x: pd.to_datetime(x.astype("int64"), unit="ms"))
    take(_RE_EPOCH_S, lambda x: pd.to_datetime(x.astype("int64"), unit="s"))
    take(_RE_ISO, iso)
    take(_RE_RFC, lambda x: pd.to_datetime(x, format="%a, %d %b %Y %H:%M:%S %z", errors="coerce", utc=True).dt.tz_convert(None))
    take(_RE_MON_D_Y, lambda x: pd.to_datetime(x, format="%b %d, %Y", errors="coerce"))
    take(_RE_D_MON_Y, lambda x: pd.to_datetime(x, format="%d %b %Y", errors="coerce"))

    m = txt.str.match(_RE_SLASH, na=False) & out.isna()
    if m.any():
        x = txt[m]
        has_time = x.str.contains(" ")
        fmts = ["%d/%m/%Y", "%m/%d/%Y"] if dayfirst else ["%m/%d/%Y", "%d/%m/%Y"]
        res = pd.Series(pd.NaT, index=x.index, dtype="datetime64[ns]")
        for f in fmts:  # preferred order first, the other order only when the first is impossible
            todo = res.isna()
            if not todo.any():
                break
            for ht, suffix in ((True, " %H:%M"), (False, "")):
                sel = todo & (has_time == ht)
                if sel.any():
                    res[sel] = pd.to_datetime(x[sel], format=f + suffix, errors="coerce")
        out[m] = res
    invalid = s.notna() & out.isna()
    return out, invalid

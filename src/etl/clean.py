"""Standardise, deduplicate, validate and reconcile entity frames."""
from __future__ import annotations

import re

import numpy as np
import pandas as pd
import pandera.pandas as pa

from .extract import ENTITY_COLUMNS, flag
from .normalize import norm_category, norm_enum, norm_id, norm_text
from .schemas import SPECS, schema

META = ["source_file", "source_ref", "_issues"]


# ----------------------------------------------------------------------------- standardise
def standardise(entity: str, df: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
    spec = SPECS[entity]
    df = df.copy()
    for c in spec.id_cols:
        df[c] = norm_id(df[c])
    for c in spec.enum_cols:
        df[c] = norm_enum(df[c])
    for c in spec.text_cols:
        df[c] = norm_text(df[c])
    for c in spec.category_cols:
        df[c], unmapped = norm_category(df[c])
        flag(df, unmapped, f"unmapped_category:{c}")
    if entity == "sellers":
        df["country"] = df["seller_location"].map(lambda x: None if x is None else str(x).split(",")[-1].strip())
        miss = df["account_age_days"].isna() & df["registration_date"].notna()
        df.loc[miss, "account_age_days"] = (as_of - df.loc[miss, "registration_date"]).dt.days
        flag(df, miss, "derived:account_age_days")
    if entity == "products":
        df["product_name"] = norm_text(df["product_name"])
    if entity == "investigations":
        neg = df["processing_time_hours"] < 0
        df.loc[neg, "processing_time_hours"] = np.nan
        flag(df, neg, "invalid_value_nulled:processing_time_hours")
    if entity in ("transactions",):
        df["transaction_frequency"] = pd.to_numeric(df["transaction_frequency"], errors="coerce")
    if entity in ("ml_holdout_seller_labels", "ml_holdout_violation_labels"):
        for c in ("is_high_risk_truth", "is_true_violation"):
            if c in df:
                df[c] = pd.to_numeric(df[c], errors="coerce")
    if entity == "ref_sla_target":
        df["target_hours"] = pd.to_numeric(df["target_hours"], errors="coerce")
    return df


# ----------------------------------------------------------------------------- dedup
def _row_hash(df: pd.DataFrame, cols: list[str]) -> pd.Series:
    return pd.util.hash_pandas_object(df[cols].astype(str), index=False)


def deduplicate(entity: str, df: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Returns (survivors, duplicate_log, conflict_rejects).

    1. exact duplicates (all canonical values equal) -> dropped, logged.
    2. same key, different content -> one survivor chosen by source priority, completeness and
       name quality; missing survivor fields are filled from the other copies (logged as a flag).
    3. natural-key conflicts (different ids for the same real-world record, e.g. a case entered twice
       with opposite outcomes) -> lowest id kept, others rejected for human review.
    """
    spec = SPECS[entity]
    cols = ENTITY_COLUMNS[entity]
    df = df.sort_values(["_prio", "_order"], kind="stable").reset_index(drop=True)
    logs = []

    h = _row_hash(df, cols)
    dup = h.duplicated(keep="first")
    if dup.any():
        first = df.loc[~dup].assign(_h=h[~dup]).set_index("_h")
        d = df.loc[dup, ["source_file", "source_ref"]].copy()
        d["kind"] = "exact"
        d["key"] = df.loc[dup, spec.key].values if spec.key else None
        d["kept_source_file"] = first.loc[h[dup], "source_file"].values
        d["kept_source_ref"] = first.loc[h[dup], "source_ref"].values
        d["differing_columns"] = ""
        logs.append(d)
    df = df.loc[~dup].reset_index(drop=True)

    if spec.key:
        k = df[spec.key]
        multi = k.notna() & k.duplicated(keep=False)
        if multi.any():
            grp = df.loc[multi].copy()
            nonnull = grp[cols].notna().sum(axis=1)
            name_col = next((c for c in ("seller_name", "product_name") if c in grp), None)
            grp["_nonnull"] = -nonnull
            grp["_caps"] = grp[name_col].fillna("").map(lambda x: x.isupper() or x != x.strip()) if name_col else False
            grp = grp.sort_values(["_prio", "_nonnull", "_caps", "_order"], kind="stable").drop(columns=["_nonnull", "_caps"])
            survivor = grp.drop_duplicates(spec.key, keep="first").set_index(spec.key)
            coalesced = grp.groupby(spec.key, sort=False)[cols[1:] if cols[0] == spec.key else cols].first()
            merged = survivor.copy()
            for c in coalesced.columns:
                if c == spec.key:
                    continue
                fill = merged[c].isna() & coalesced[c].notna()
                if fill.any():
                    merged.loc[fill, c] = coalesced.loc[fill[fill].index, c]
                    merged.loc[fill, "_issues"] = merged.loc[fill, "_issues"] + f"filled_from_duplicate:{c};"
            losers = grp.drop(index=grp.drop_duplicates(spec.key, keep="first").index)
            sv = survivor.loc[losers[spec.key]]
            diff = []
            for (_, lr), (_, sr) in zip(losers[cols].iterrows(), sv.reset_index()[cols].iterrows(), strict=True):
                diff.append(",".join(c for c in cols if not (pd.isna(lr[c]) and pd.isna(sr[c])) and str(lr[c]) != str(sr[c])))
            d = losers[["source_file", "source_ref"]].copy()
            d["kind"] = "same_key"
            d["key"] = losers[spec.key].values
            d["kept_source_file"] = sv["source_file"].values
            d["kept_source_ref"] = sv["source_ref"].values
            d["differing_columns"] = diff
            logs.append(d)
            df = pd.concat([df.loc[~multi], merged.reset_index()[df.columns]], ignore_index=True)

    conflicts = pd.DataFrame()
    if spec.natural_key:
        nk = df[spec.natural_key]
        ok = nk.notna().all(axis=1)
        g = df.loc[ok].groupby(spec.natural_key)[spec.key].transform("nunique")
        sus = df.loc[ok].index[g > 1]
        if len(sus):
            sub = df.loc[sus].sort_values(spec.key)
            keep = sub.drop_duplicates(spec.natural_key, keep="first")
            drop = sub.drop(index=keep.index)
            kept_id = keep.set_index(spec.natural_key)[spec.key]
            conflicts = drop.copy()
            conflicts["reject_reason"] = [f"conflicting_duplicate_record(kept={kept_id.loc[tuple(r)]})"
                                          for r in drop[spec.natural_key].itertuples(index=False)]
            df = df.drop(index=drop.index)
    dup_log = pd.concat(logs, ignore_index=True) if logs else pd.DataFrame(
        columns=["source_file", "source_ref", "kind", "key", "kept_source_file", "kept_source_ref", "differing_columns"])
    dup_log.insert(0, "entity", entity)
    return df.reset_index(drop=True), dup_log, conflicts


# ----------------------------------------------------------------------------- validate
_CHECK_LABEL = [(r"^not_nullable", "missing"), (r"^str_matches", "bad_format"), (r"^isin", "not_allowed"),
                (r"^(greater_than|less_than|in_range|ge|le|gt|lt)", "out_of_range")]


def _label(check: str) -> str:
    for pat, lab in _CHECK_LABEL:
        if re.match(pat, str(check)):
            return lab
    return str(check)


def validate(entity: str, df: pd.DataFrame, as_of: pd.Timestamp) -> tuple[pd.DataFrame, pd.DataFrame]:
    df = df.reset_index(drop=True)
    reasons: dict[int, list[str]] = {}
    try:
        schema(entity, as_of).validate(df, lazy=True)
    except pa.errors.SchemaErrors as err:
        fc = err.failure_cases
        for r in fc.itertuples(index=False):
            if pd.isna(r.index):
                continue
            col = r.column if isinstance(r.column, str) and r.column != entity else "row"
            reasons.setdefault(int(r.index), []).append(f"{_label(r.check)}:{col}")
    if not reasons:
        return df, df.iloc[0:0].assign(reject_reason=pd.Series(dtype=str))
    bad = df.index.isin(list(reasons))
    rej = df.loc[bad].copy()
    parse = rej["_issues"].str.split(";").map(lambda xs: [x for x in xs if x.startswith("invalid_")])
    rej["reject_reason"] = [";".join(sorted(set(reasons[i] + p))) for i, p in zip(rej.index, parse, strict=True)]
    return df.loc[~bad].reset_index(drop=True), rej


# ----------------------------------------------------------------------------- reconcile
def _move(good: dict, rejected: dict, entity: str, mask: pd.Series, reason: str) -> None:
    if not mask.any():
        return
    r = good[entity].loc[mask].copy()
    r["reject_reason"] = reason
    rejected[entity] = pd.concat([rejected[entity], r], ignore_index=True)
    good[entity] = good[entity].loc[~mask].reset_index(drop=True)


def reconcile(good: dict, rejected: dict) -> None:
    """Cross-entity integrity in dependency order. Orphans are rejected; a missing seller id is repaired
    from the product's owner when the product is known. Chronology problems are flagged, not rejected."""
    G = good
    sellers = set(G["sellers"]["seller_id"])
    # legacy onboarding rows carry no verification status: take the latest KYC vendor result
    k = G["seller_kyc_checks"].dropna(subset=["kyc_status"]).sort_values("checked_at").drop_duplicates("seller_id", keep="last")
    s = G["sellers"]
    fill = s["verification_status"].isna() & s["seller_id"].isin(k["seller_id"])
    s.loc[fill, "verification_status"] = s.loc[fill, "seller_id"].map(k.set_index("seller_id")["kyc_status"])
    flag(s, fill, "filled_from_kyc:verification_status")
    _move(G, rejected, "products", ~G["products"]["seller_id"].isin(sellers), "orphan_fk:seller_id")
    owner = G["products"].set_index("product_id")["seller_id"]
    listed = G["products"].set_index("product_id")["listing_date"]

    for ent in ("transactions", "violations"):
        d = G[ent]
        has_p = d["product_id"].notna()
        _move(G, rejected, ent, has_p & ~d["product_id"].isin(owner.index), "orphan_fk:product_id")
        d = G[ent]
        own = d["product_id"].map(owner)
        unknown_s = ~d["seller_id"].isin(sellers)
        repair = unknown_s & own.notna()
        d.loc[repair, "seller_id"] = own[repair]
        flag(d, repair, "repaired_fk:seller_id_from_product")
        G[ent] = d
        _move(G, rejected, ent, unknown_s & own.isna(), "orphan_fk:seller_id")
        d = G[ent]
        own = d["product_id"].map(owner)
        _move(G, rejected, ent, own.notna() & (own != d["seller_id"]), "fk_mismatch:seller_not_product_owner")
    t = G["transactions"]
    flag(t, t["transaction_date"] < t["product_id"].map(listed), "chronology:transaction_before_listing")

    vids = G["violations"].set_index("violation_id")["violation_date"]
    i = G["investigations"]
    _move(G, rejected, "investigations", ~i["violation_id"].isin(vids.index), "orphan_fk:violation_id")
    i = G["investigations"]
    flag(i, i["investigator_id"].notna() & ~i["investigator_id"].isin(set(G["investigators"]["investigator_id"])), "unknown_investigator")
    flag(i, i["investigation_start"] < i["violation_id"].map(vids), "chronology:investigation_before_violation")

    e = G["enforcement"]
    _move(G, rejected, "enforcement", ~e["seller_id"].isin(sellers), "orphan_fk:seller_id")
    e = G["enforcement"]
    _move(G, rejected, "enforcement", e["violation_id"].notna() & ~e["violation_id"].isin(vids.index), "orphan_fk:violation_id")
    e = G["enforcement"]
    flag(e, e["violation_id"].isna(), "missing_link:violation_id")
    flag(e, e["enforcement_date"] < e["violation_id"].map(vids), "chronology:enforcement_before_violation")

    enf = G["enforcement"].set_index("enforcement_id")
    a = G["appeals"]
    _move(G, rejected, "appeals", ~a["enforcement_id"].isin(enf.index), "orphan_fk:enforcement_id")
    a = G["appeals"]
    _move(G, rejected, "appeals", a["enforcement_id"].map(enf["seller_id"]) != a["seller_id"], "fk_mismatch:seller_not_enforcement_seller")
    a = G["appeals"]
    # appeal dates are day-precision in the source: compare calendar days, not timestamps
    flag(a, a["appeal_date"].dt.normalize() < a["enforcement_id"].map(enf["enforcement_date"]).dt.normalize(),
         "chronology:appeal_before_enforcement")

    for ref in ("seller_kyc_checks", "seller_watchlist", "seller_notes"):
        _move(G, rejected, ref, ~G[ref]["seller_id"].isin(sellers), "orphan_fk:seller_id")

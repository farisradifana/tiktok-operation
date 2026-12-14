"""Clean synthetic entity tables with a hidden ground truth.

Generation order follows the business chronology:
sellers -> products -> transactions -> violations -> investigations -> enforcement -> appeals,
plus an independent operational event log. Noise is NOT added here (see noise.py / writers).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import config as C

HOUR = np.timedelta64(1, "h")
DAY = np.timedelta64(1, "D")

# Story windows (fictional, documented in docs/DATA_GENERATION.md)
POLICY_RULE_START = np.datetime64("2026-10-15")  # new claim-keyword rule (POL-2026-10) goes live
STAFFING_DIP_START = np.datetime64("2026-10-01")  # reviewer staffing shortfall -> investigation backlog


@dataclass
class Tables:
    sellers: pd.DataFrame
    products: pd.DataFrame
    transactions: pd.DataFrame
    violations: pd.DataFrame
    investigations: pd.DataFrame
    enforcement: pd.DataFrame
    appeals: pd.DataFrame
    operational_events: pd.DataFrame
    investigators: pd.DataFrame


def _d64(d) -> np.datetime64:
    return np.datetime64(pd.Timestamp(d))


def _rand_between(rng, lo: np.ndarray, hi: np.ndarray, power: float = 1.0) -> np.ndarray:
    """Random datetimes in [lo, hi]; power<1 skews toward hi (growth over time)."""
    lo = lo.astype("datetime64[s]")
    hi = hi.astype("datetime64[s]")
    span = (hi - lo).astype(np.int64)
    span = np.maximum(span, 0)
    u = rng.random(len(span)) ** power
    return lo + (u * span).astype(np.int64).astype("timedelta64[s]")


def _timeline(rng, n: int, start, end, growth: float = 1.5) -> np.ndarray:
    """Datetimes on a platform timeline with linear growth: density proportional to 1 + growth*x, x in [0,1]."""
    lo = _d64(start).astype("datetime64[s]")
    span = (_d64(end).astype("datetime64[s]") - lo).astype(np.int64)
    u = rng.random(n)
    a = growth / 2.0
    x = (-1 + np.sqrt(1 + 4 * a * u * (1 + a))) / (2 * a)
    return lo + (x * span).astype(np.int64).astype("timedelta64[s]")


def _not_before(rng, ts: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """Keep ts where ts >= lo; otherwise redraw uniformly in [lo, hi]."""
    bad = ts < lo
    if bad.any():
        ts = ts.copy()
        ts[bad] = _rand_between(rng, lo[bad], hi[bad])
    return ts


# ---------------------------------------------------------------------------
def make_sellers(cfg: C.GeneratorConfig, rng: np.random.Generator) -> pd.DataFrame:
    n = cfg.n("sellers")
    ids = np.array([f"S{i:05d}" for i in range(1, n + 1)])
    arch_names = list(cfg.archetype_mix)
    arch = rng.choice(arch_names, size=n, p=list(cfg.archetype_mix.values()))
    # Demo anchors: S00025 is a documented repeat offender used in examples.
    if n >= 25:
        arch[24] = "repeat_offender"

    reg = _rand_between(rng, np.full(n, _d64(cfg.seller_reg_start)), np.full(n, _d64(cfg.seller_reg_end)), 1.0)
    fr = arch == "fraud_ring"
    reg[fr] = _rand_between(rng, np.full(fr.sum(), _d64("2026-01-01")), np.full(fr.sum(), _d64("2026-09-30")))
    reg = reg.astype("datetime64[D]")

    countries = list(C.COUNTRY_WEIGHTS)
    country = rng.choice(countries, size=n, p=list(C.COUNTRY_WEIGHTS.values()))
    city = np.array([C.LOCATIONS[c][rng.integers(len(C.LOCATIONS[c]))] for c in country])

    cat = rng.choice(C.CATEGORIES, size=n, p=C.CATEGORY_WEIGHTS)
    w1 = ["Sinar", "Maju", "Berkah", "Golden", "Lucky", "Urban", "Nusantara", "Prima", "Bright", "Happy", "Royal",
          "Mega", "Star", "Green", "Blue", "Sakura", "Lotus", "Harbor", "Saigon", "Manila"]
    w2 = ["Jaya", "Mart", "Home", "Style", "Beauty", "Tech", "Living", "Outfit", "Corner", "Hub", "Gallery", "Supply", "Kids", "Gear"]
    w3 = ["Store", "Shop", "Official", "Co", "Collection", "ID", "Official Store", "Trading"]
    name = np.array([f"{w1[a]} {w2[b]} {w3[c]}" for a, b, c in zip(rng.integers(len(w1), size=n), rng.integers(len(w2), size=n), rng.integers(len(w3), size=n), strict=True)])
    suffix = rng.random(n) < 0.25
    name[suffix] = np.char.add(name[suffix], np.char.add(" ", rng.integers(1, 99, suffix.sum()).astype(str)))

    vprob = {
        "normal": [0.85, 0.08, 0.05, 0.02],
        "risky": [0.65, 0.15, 0.15, 0.05],
        "fraud_ring": [0.30, 0.25, 0.35, 0.10],
        "repeat_offender": [0.75, 0.10, 0.10, 0.05],
    }
    vstat = np.empty(n, dtype=object)
    for a, p in vprob.items():
        m = arch == a
        vstat[m] = rng.choice(["verified", "pending", "unverified", "rejected"], size=m.sum(), p=p)

    as_of = _d64(cfg.as_of).astype("datetime64[D]")
    return pd.DataFrame({
        "seller_id": ids,
        "seller_name": name,
        "registration_date": reg,
        "seller_location": np.char.add(np.char.add(city.astype(str), ", "), country.astype(str)),
        "country": country,
        "seller_category": cat,
        "seller_status": "active",  # finalised after enforcement
        "verification_status": vstat,
        "account_age_days": (as_of - reg).astype(int),
        "_archetype": arch,
    })


# ---------------------------------------------------------------------------
def make_products(cfg, rng, sellers: pd.DataFrame) -> pd.DataFrame:
    n = cfg.n("products")
    ns = len(sellers)
    arch = sellers["_archetype"].to_numpy()
    mult = np.select([arch == "fraud_ring", arch == "repeat_offender", arch == "risky"], [2.5, 1.5, 1.2], 1.0)
    w = rng.lognormal(0, 0.8, ns) * mult
    extra = rng.multinomial(max(n - ns, 0), w / w.sum()) if n > ns else np.zeros(ns, int)
    counts = 1 + extra if n >= ns else np.bincount(rng.choice(ns, n), minlength=ns)
    s_idx = np.repeat(np.arange(ns), counts)[:n]

    s_cat = sellers["seller_category"].to_numpy()[s_idx]
    own = rng.random(n) < 0.85
    cat = np.where(own, s_cat, rng.choice(C.CATEGORIES, size=n, p=C.CATEGORY_WEIGHTS))
    adj = rng.choice(C.ADJECTIVES, size=n)
    noun = np.array([C.PRODUCT_NOUNS[c][rng.integers(len(C.PRODUCT_NOUNS[c]))] for c in cat])
    variant = rng.choice(["", " - Black", " - White", " (2 pcs)", " 250ml", " Size M", " Set", " 2026 Edition"], size=n)
    pname = np.char.add(np.char.add(np.char.add(adj.astype(str), " "), noun.astype(str)), variant.astype(str))

    s_arch = arch[s_idx]
    p_risky = np.select([s_arch == "fraud_ring", s_arch == "repeat_offender", s_arch == "risky"], [0.45, 0.30, 0.20], 0.03)
    risky_text = rng.random(n) < p_risky
    desc = []
    for i in range(n):
        parts = list(rng.choice(C.SAFE_PHRASES, size=2, replace=False))
        if risky_text[i]:
            parts.insert(int(rng.integers(0, 3)), C.RISKY_PHRASES[rng.integers(len(C.RISKY_PHRASES))])
        desc.append(f"{pname[i]}. " + ", ".join(parts).capitalize() + ".")
    desc = np.array(desc, dtype=object)

    sensitive = np.isin(cat, ["Health & Supplements", "Beauty & Personal Care", "Electronics", "Mother & Baby"])
    risk_cat = np.where(
        risky_text & np.isin(cat, ["Health & Supplements"]), "restricted",
        np.where(risky_text, "high", np.where(sensitive & (rng.random(n) < 0.35), "medium", "low")),
    )

    med = np.array([C.CATEGORY_PRICE[c][0] for c in cat], float)
    sig = np.array([C.CATEGORY_PRICE[c][1] for c in cat], float)
    price = med * rng.lognormal(0, sig)
    cheap = (s_arch == "fraud_ring") & (rng.random(n) < 0.3)
    price[cheap] *= rng.uniform(0.15, 0.4, cheap.sum())
    price = np.round(np.maximum(price, 0.5), 2)

    reg = sellers["registration_date"].to_numpy()[s_idx].astype("datetime64[s]")
    hi = np.full(n, _d64(cfg.as_of) - 10 * DAY).astype("datetime64[s]")
    listing = _rand_between(rng, reg, np.maximum(hi, reg), 2.2).astype("datetime64[D]")

    lstat = rng.choice(["active", "pending_review", "delisted"], size=n, p=[0.91, 0.03, 0.06])
    return pd.DataFrame({
        "product_id": np.array([f"P{i:06d}" for i in range(1, n + 1)]),
        "seller_id": sellers["seller_id"].to_numpy()[s_idx],
        "product_name": pname,
        "product_category": cat,
        "product_description": desc,
        "listing_status": lstat,
        "product_price": price,
        "listing_date": listing,
        "policy_risk_category": risk_cat,
        "_risky_text": risky_text,
        "_seller_idx": s_idx,
    })


# ---------------------------------------------------------------------------
def make_transactions(cfg, rng, sellers, products) -> pd.DataFrame:
    n = cfg.n("transactions")
    arch = sellers["_archetype"].to_numpy()
    p_arch = arch[products["_seller_idx"].to_numpy()]
    w = rng.lognormal(0, 1.0, len(products)) * np.select([p_arch == "fraud_ring", p_arch == "repeat_offender"], [3.0, 1.3], 1.0)
    w[products["listing_status"].to_numpy() == "pending_review"] = 0
    end_ts = _d64(cfg.as_of) + np.timedelta64(23, "h")
    ts = _timeline(rng, n, cfg.activity_start, end_ts, growth=1.6)
    campaign = rng.random(n) < 0.03  # mega-sale days (11.11 / 12.12, fictional campaign calendar)
    days = np.array(["2025-11-11", "2025-12-12", "2026-11-11", "2026-12-12"], dtype="datetime64[s]")
    ts[campaign] = days[rng.integers(0, 4, campaign.sum())] + (rng.random(campaign.sum()) * 86399).astype("int64").astype("timedelta64[s]")
    ts = np.minimum(ts, end_ts.astype("datetime64[s]"))
    # choose a product among those already listed at ts, proportional to popularity
    ldate = products["listing_date"].to_numpy().astype("datetime64[s]")
    order = np.argsort(ldate, kind="stable")
    cw = np.cumsum(w[order])
    k = np.searchsorted(ldate[order], ts, side="right")
    k = np.maximum(k, 1)
    pick = np.searchsorted(cw, rng.random(n) * cw[k - 1], side="right")
    pi = order[np.minimum(pick, len(order) - 1)]
    t_arch = p_arch[pi]
    start = ldate[pi]
    end = np.full(n, end_ts).astype("datetime64[s]")
    ts = np.maximum(ts, start)
    # Fraud-ring bursts: activity concentrated in a few short windows per seller
    fr = t_arch == "fraud_ring"
    if fr.any():
        s_of = products["_seller_idx"].to_numpy()[pi[fr]]
        centers = {}
        out = []
        for s_, lo_ in zip(s_of, start[fr], strict=True):
            if s_ not in centers:
                kk = int(rng.integers(2, 4))
                centers[s_] = _rand_between(rng, np.full(kk, max(lo_, _d64(cfg.activity_start))), np.full(kk, end[0]))
            c = centers[s_][rng.integers(len(centers[s_]))]
            out.append(c + np.timedelta64(int(rng.normal(0, 2.5 * 86400)), "s"))
        out = np.array(out, dtype="datetime64[s]")
        ts[fr] = np.clip(out, start[fr], end[fr])

    price = products["product_price"].to_numpy()[pi]
    qty = 1 + rng.poisson(0.35, n)
    value = price * qty * rng.uniform(0.85, 1.0, n)
    inflate = fr & (rng.random(n) < 0.15)
    value[inflate] *= rng.uniform(5, 20, inflate.sum())
    value = np.round(value, 2)

    pay = rng.choice(["paid", "pending", "failed", "chargeback"], size=n, p=[0.93, 0.02, 0.03, 0.02])
    cb = fr & (rng.random(n) < 0.10)
    pay[cb] = "chargeback"
    p_ref = np.select([t_arch == "fraud_ring", t_arch == "repeat_offender", t_arch == "risky"], [0.20, 0.12, 0.09], 0.04)
    ref = np.full(n, "none", dtype=object)
    has_ref = np.isin(pay, ["paid", "chargeback"]) & (rng.random(n) < p_ref)
    ref[has_ref] = rng.choice(["refunded", "requested", "rejected"], size=has_ref.sum(), p=[0.7, 0.15, 0.15])

    mean_r = np.select([t_arch == "fraud_ring", t_arch == "repeat_offender", t_arch == "risky"], [3.1, 3.4, 3.9], 4.5)
    rating = np.clip(np.round(rng.normal(mean_r, 0.8)), 1, 5)
    rated = (pay == "paid") & (ref == "none") & (rng.random(n) < 0.6)
    rating = np.where(rated, rating, np.nan)

    df = pd.DataFrame({
        "seller_id": products["seller_id"].to_numpy()[pi],
        "product_id": products["product_id"].to_numpy()[pi],
        "transaction_date": ts,
        "order_value": value,
        "payment_status": pay,
        "refund_status": ref,
        "customer_rating": rating,
    }).sort_values("transaction_date", kind="stable").reset_index(drop=True)
    df.insert(0, "transaction_id", [f"T{i:07d}" for i in range(1, n + 1)])
    # transaction_frequency = seller's transaction count on the same calendar day (velocity signal)
    day = df["transaction_date"].dt.floor("D")
    df["transaction_frequency"] = df.groupby([df["seller_id"], day])["transaction_id"].transform("size").astype(int)
    return df[["transaction_id", "seller_id", "product_id", "transaction_date", "order_value", "payment_status",
               "refund_status", "transaction_frequency", "customer_rating"]]


# ---------------------------------------------------------------------------
_TYPE_BY_ARCH = {
    "normal": {"misleading_description": .30, "restricted_category": .15, "unsafe_product": .12, "fake_reviews": .10,
               "price_manipulation": .08, "counterfeit": .07, "ip_infringement": .06, "prohibited_item": .04,
               "off_platform_transaction": .05, "transaction_fraud": .03},
    "risky": {"counterfeit": .22, "misleading_description": .22, "ip_infringement": .14, "prohibited_item": .10,
              "unsafe_product": .08, "fake_reviews": .08, "restricted_category": .06, "price_manipulation": .05,
              "off_platform_transaction": .03, "transaction_fraud": .02},
    "repeat_offender": {"counterfeit": .25, "ip_infringement": .18, "misleading_description": .18, "prohibited_item": .12,
                        "fake_reviews": .08, "off_platform_transaction": .07, "unsafe_product": .05,
                        "price_manipulation": .04, "restricted_category": .02, "transaction_fraud": .01},
    "fraud_ring": {"transaction_fraud": .28, "fake_reviews": .22, "price_manipulation": .18, "off_platform_transaction": .15,
                   "counterfeit": .08, "misleading_description": .05, "prohibited_item": .02, "ip_infringement": .01,
                   "unsafe_product": .005, "restricted_category": .005},
}
_SEV_BY_TYPE = {  # low, medium, high, critical
    "counterfeit": [.10, .35, .40, .15], "prohibited_item": [.05, .25, .40, .30], "misleading_description": [.45, .40, .13, .02],
    "price_manipulation": [.20, .45, .28, .07], "fake_reviews": [.25, .45, .25, .05], "transaction_fraud": [.02, .18, .45, .35],
    "ip_infringement": [.15, .45, .32, .08], "unsafe_product": [.05, .30, .40, .25], "restricted_category": [.35, .45, .17, .03],
    "off_platform_transaction": [.20, .50, .25, .05],
}


def make_violations(cfg, rng, sellers, products):
    n = cfg.n("violations")
    arch = sellers["_archetype"].to_numpy()
    pcount = np.bincount(products["_seller_idx"].to_numpy(), minlength=len(sellers))
    rate = np.select([arch == "repeat_offender", arch == "fraud_ring", arch == "risky"], [15.0, 10.0, 6.0], 1.0)
    # per-product weight so that a seller's total weight is sqrt(#products) * rate
    p_seller = products["_seller_idx"].to_numpy()
    pw = (rate * np.sqrt(pcount) / np.maximum(pcount, 1))[p_seller]
    end_ts = (_d64(cfg.as_of) + np.timedelta64(23, "h")).astype("datetime64[s]")
    vdate = _timeline(rng, n, cfg.activity_start, end_ts, growth=1.2)
    ldate = products["listing_date"].to_numpy().astype("datetime64[s]")
    order = np.argsort(ldate, kind="stable")
    cw = np.cumsum(pw[order])
    k = np.maximum(np.searchsorted(ldate[order], vdate, side="right"), 1)
    p_idx = order[np.minimum(np.searchsorted(cw, rng.random(n) * cw[k - 1], side="right"), len(order) - 1)]
    s_idx = p_seller[p_idx]
    v_arch = arch[s_idx]
    lo = np.maximum(ldate[p_idx], _d64(cfg.activity_start).astype("datetime64[s]"))
    hi = np.full(n, end_ts)
    vdate = np.maximum(vdate, lo)

    vtype = np.empty(n, dtype=object)
    for a, dist in _TYPE_BY_ARCH.items():
        m = v_arch == a
        vtype[m] = rng.choice(list(dist), size=m.sum(), p=np.array(list(dist.values())) / sum(dist.values()))
    risky_text = products["_risky_text"].to_numpy()[p_idx]
    bias = risky_text & (rng.random(n) < 0.5)
    vtype[bias] = rng.choice(["counterfeit", "misleading_description", "prohibited_item"], size=bias.sum())

    # Story: new claim-keyword rule (2026-10-15) raises misleading_description flags in Beauty/Health
    pcat = products["product_category"].to_numpy()[p_idx]
    claim_cat = np.isin(pcat, ["Beauty & Personal Care", "Health & Supplements"])
    spike = claim_cat & (rng.random(n) < 0.18)
    vdate[spike] = _rand_between(rng, np.maximum(lo[spike], POLICY_RULE_START.astype("datetime64[s]")), hi[spike])
    in_window = vdate >= POLICY_RULE_START.astype("datetime64[s]")
    to_mis = claim_cat & in_window & (rng.random(n) < 0.6)
    vtype[to_mis] = "misleading_description"

    sev = np.empty(n, dtype=object)
    for t, p in _SEV_BY_TYPE.items():
        m = vtype == t
        sev[m] = rng.choice(C.SEVERITIES, size=m.sum(), p=p)

    src = rng.choice(C.DETECTION_SOURCES, size=n, p=[0.32, 0.28, 0.20, 0.10, 0.10])
    brand = np.isin(vtype, ["counterfeit", "ip_infringement"]) & (rng.random(n) < 0.35)
    src[brand] = "brand_report"
    src[to_mis] = np.where(rng.random(to_mis.sum()) < 0.8, "rule_engine", src[to_mis])

    base = np.select([v_arch == "repeat_offender", v_arch == "fraud_ring", v_arch == "risky"], [0.92, 0.90, 0.82], 0.60)
    mod = pd.Series(src).map({"ml_model": -0.05, "rule_engine": -0.10, "user_report": -0.10, "manual_review": 0.10, "brand_report": 0.05}).to_numpy()
    p_true = base + mod
    p_true[to_mis & (src == "rule_engine")] -= 0.30  # over-broad keyword rule -> false positives
    is_true = rng.random(n) < np.clip(p_true, 0.05, 0.98)

    df = pd.DataFrame({
        "seller_id": sellers["seller_id"].to_numpy()[s_idx],
        "product_id": products["product_id"].to_numpy()[p_idx],
        "violation_type": vtype,
        "violation_severity": sev,
        "detection_source": src,
        "violation_date": vdate,
        "violation_status": "open",
        "_is_true": is_true,
        "_archetype": v_arch,
        "_rule_window": to_mis,
        "_product_category": pcat,
    }).sort_values("violation_date", kind="stable").reset_index(drop=True)
    df.insert(0, "violation_id", [f"V{i:06d}" for i in range(1, n + 1)])
    return df


# ---------------------------------------------------------------------------
def make_investigators(rng, k: int = 60) -> pd.DataFrame:
    team = np.array(["Trust & Safety Ops"] * 40 + ["Seller Risk"] * 12 + ["Product Compliance"] * 8)[:k]
    speed = rng.lognormal(0, 0.3, k)
    speed[rng.choice(k, 4, replace=False)] *= 1.8  # a few slow reviewers (bottleneck story)
    return pd.DataFrame({
        "investigator_id": [f"R{i:03d}" for i in range(1, k + 1)],
        "team": team,
        "_speed": speed,
        "_error_rate": rng.uniform(0.03, 0.12, k),
        "hire_wave": rng.choice(["2023", "2024", "2025", "2026"], size=k, p=[.3, .3, .25, .15]),
    })


def make_investigations(cfg, rng, violations: pd.DataFrame, investigators: pd.DataFrame):
    n = min(cfg.n("investigations"), len(violations))
    sev = violations["violation_severity"].to_numpy()
    w = pd.Series(sev).map({"critical": 1.0, "high": 0.95, "medium": 0.85, "low": 0.6}).to_numpy()
    w = w * np.where(violations["detection_source"].to_numpy() == "manual_review", 1.3, 1.0)
    chosen = np.sort(rng.choice(len(violations), size=n, replace=False, p=w / w.sum()))
    v = violations.iloc[chosen]
    vsev = v["violation_severity"].to_numpy()
    vdate = v["violation_date"].to_numpy().astype("datetime64[s]")
    as_of = (_d64(cfg.as_of) + np.timedelta64(23, "h")).astype("datetime64[s]")

    k = len(investigators)
    iv = rng.integers(0, k, n)
    speed = investigators["_speed"].to_numpy()[iv]
    err = investigators["_error_rate"].to_numpy()[iv]

    dip = vdate >= STAFFING_DIP_START.astype("datetime64[s]")
    lag_mean = pd.Series(vsev).map({"critical": 3, "high": 8, "medium": 16, "low": 30}).to_numpy() * np.where(dip, 2.5, 1.0)
    start = vdate + (rng.exponential(lag_mean) * 3600).astype("int64").astype("timedelta64[s]")
    med = pd.Series(vsev).map({"critical": 14, "high": 26, "medium": 40, "low": 60}).to_numpy()
    proc_h = med * speed * rng.lognormal(0, 0.45, n) * np.where(dip, 1.4, 1.0)
    end = start + (proc_h * 3600).astype("int64").astype("timedelta64[s]")

    queued = start > as_of
    start = np.where(queued, as_of, start)
    open_ = end > as_of

    status = np.where(open_, np.where(queued, "open", "in_progress"), "closed").astype(object)
    escal = (vsev == "critical") & (rng.random(n) < 0.03)
    status[escal & ~open_] = "escalated"

    truth = v["_is_true"].to_numpy()
    wrong = rng.random(n) < err
    insuff = rng.random(n) < 0.05
    result = np.where(truth ^ wrong, "violation_confirmed", "no_violation").astype(object)
    result[insuff & ~truth] = "insufficient_evidence"
    result[status == "escalated"] = "escalated"
    result[open_] = None

    sla_h = pd.Series(vsev).map(C.SLA_HOURS).to_numpy()
    elapsed = (as_of - start).astype("int64") / 3600
    sla = np.where(open_, np.where(elapsed > sla_h, "breached", "pending"), np.where(proc_h <= sla_h, "met", "breached"))

    df = pd.DataFrame({
        "investigation_id": [f"INV{i:06d}" for i in range(1, n + 1)],
        "violation_id": v["violation_id"].to_numpy(),
        "investigator_id": investigators["investigator_id"].to_numpy()[iv],
        "investigation_start": start,
        "investigation_end": np.where(open_, np.datetime64("NaT"), end).astype("datetime64[s]"),
        "investigation_status": status,
        "investigation_result": result,
        "processing_time_hours": np.where(open_, np.nan, np.round(proc_h, 2)),
        "sla_status": sla,
    })
    return df


def resolve_violation_status(cfg, rng, violations, investigations):
    """Set violation_status and decision time from investigations or automated handling."""
    v = violations
    as_of = (_d64(cfg.as_of) + np.timedelta64(23, "h")).astype("datetime64[s]")
    inv = investigations.set_index("violation_id")
    status = np.full(len(v), "open", dtype=object)
    decided = np.full(len(v), np.datetime64("NaT"), dtype="datetime64[s]")
    channel = np.full(len(v), "none", dtype=object)

    pos = v.index[v["violation_id"].isin(inv.index)].to_numpy()
    r = inv.loc[v["violation_id"].to_numpy()[pos]]
    res = r["investigation_result"].to_numpy()
    status[pos] = np.select(
        [res == "violation_confirmed", np.isin(res, ["no_violation", "insufficient_evidence"])],
        ["confirmed", "dismissed"], "under_review")
    decided[pos] = r["investigation_end"].to_numpy().astype("datetime64[s]")
    channel[pos] = "manual_investigation"

    rest = np.setdiff1d(np.arange(len(v)), pos)
    vd = v["violation_date"].to_numpy().astype("datetime64[s]")[rest]
    recent = vd > as_of - 3 * DAY
    auto_src = np.isin(v["detection_source"].to_numpy()[rest], ["ml_model", "rule_engine"])
    truth = v["_is_true"].to_numpy()[rest]
    u = rng.random(len(rest))
    auto_conf = (truth & (u < 0.85)) | (~truth & (u < 0.35))
    st = np.where(recent, "open", np.where(auto_conf, "confirmed", "dismissed"))
    st = np.where(~recent & ~auto_src & (rng.random(len(rest)) < 0.25), "under_review", st)
    status[rest] = st
    decided[rest] = np.where(np.isin(st, ["confirmed", "dismissed"]),
                             vd + (rng.exponential(2.0, len(rest)) * 3600).astype("int64").astype("timedelta64[s]"),
                             np.datetime64("NaT"))
    channel[rest] = np.where(np.isin(st, ["confirmed", "dismissed"]), "automated", "none")

    v = v.copy()
    v["violation_status"] = status
    v["_decided_at"] = decided
    v["_decision_channel"] = channel
    return v


# ---------------------------------------------------------------------------
_TYPE_LABEL = {
    "warning": "Formal warning issued", "listing_removal": "Listing removed", "product_restriction": "Product category restricted",
    "fund_hold": "Settlement funds held", "temporary_suspension": "Shop temporarily suspended", "permanent_ban": "Shop permanently banned",
}
POLICY_REF = {
    "counterfeit": "FP-IP-02 s3.1", "ip_infringement": "FP-IP-02 s4.2", "prohibited_item": "FP-PROH-01 s2",
    "misleading_description": "FP-LIST-03 s5 (amended POL-2026-10)", "price_manipulation": "FP-PRICE-04 s1.3",
    "fake_reviews": "FP-REV-05 s2.4", "transaction_fraud": "FP-TXN-06 s3", "unsafe_product": "FP-SAFE-07 s1",
    "restricted_category": "FP-CAT-08 s2.2", "off_platform_transaction": "FP-TXN-06 s5.1",
}


def make_enforcement(cfg, rng, violations):
    n = cfg.n("enforcement")
    as_of = (_d64(cfg.as_of) + np.timedelta64(23, "h")).astype("datetime64[s]")
    conf = violations[(violations["violation_status"] == "confirmed") & violations["_decided_at"].notna()].copy()
    conf["_enf_date"] = conf["_decided_at"].to_numpy().astype("datetime64[s]") + (rng.uniform(0.1, 24, len(conf)) * 3600).astype("int64").astype("timedelta64[s]")
    conf = conf[conf["_enf_date"].to_numpy() <= as_of]

    if len(conf) >= n:
        base = conf.sample(n=n, random_state=int(rng.integers(1 << 31))).sort_values("_enf_date")
        rows = [base]
    else:  # some violations receive a second, stacked action (e.g. listing removal + fund hold)
        extra = conf.sample(n=n - len(conf), replace=len(conf) < n - len(conf), random_state=int(rng.integers(1 << 31)))
        extra = extra.assign(_stacked=True)
        rows = [conf, extra]
    e = pd.concat(rows).sort_values("_enf_date", kind="stable").reset_index(drop=True)
    stacked = e["_stacked"].eq(True).to_numpy() if "_stacked" in e else np.zeros(len(e), bool)

    # Base action by severity (ladder index 0..5), escalated for sellers with prior confirmed actions
    base_p = {"low": [.60, .35, .05, 0, 0, 0], "medium": [.30, .45, .15, .10, 0, 0],
              "high": [0, .37, .21, .20, .20, .02], "critical": [0, .20, .05, .25, .38, .12]}
    lvl = np.zeros(len(e), int)
    sv = e["violation_severity"].to_numpy()
    for k, p in base_p.items():
        m = sv == k
        lvl[m] = rng.choice(6, size=m.sum(), p=p)
    prior = e.groupby("seller_id").cumcount().to_numpy()
    lvl = lvl + (prior >= 4) + (prior >= 10)
    lvl = np.where(np.isin(e["violation_type"], ["counterfeit", "prohibited_item", "ip_infringement"]), np.maximum(lvl, 1), lvl)
    lvl = np.where(stacked, np.clip(lvl, 3, 3), lvl)
    lvl = np.clip(lvl, 0, 5)
    etype = np.array(C.ENFORCEMENT_LADDER, dtype=object)[lvl]

    edate = e["_enf_date"].to_numpy().astype("datetime64[s]")
    done_by = edate + 14 * DAY
    status = np.select(
        [np.isin(etype, ["warning", "listing_removal"]), etype == "temporary_suspension", etype == "fund_hold", etype == "product_restriction"],
        ["completed", np.where(done_by < as_of, "completed", "active"), np.where(edate + 30 * DAY < as_of, "completed", "active"), "active"],
        "active").astype(object)
    reason = [f"{_TYPE_LABEL[t]}: {vt.replace('_', ' ')} ({sv}) under {POLICY_REF[vt]}" for t, vt, sv in zip(etype, e["violation_type"], e["violation_severity"], strict=True)]

    return pd.DataFrame({
        "enforcement_id": [f"ENF{i:06d}" for i in range(1, len(e) + 1)],
        "seller_id": e["seller_id"].to_numpy(),
        "violation_id": e["violation_id"].to_numpy(),
        "enforcement_type": etype,
        "enforcement_date": edate,
        "enforcement_status": status,
        "enforcement_reason": reason,
        "_is_true": e["_is_true"].to_numpy(),
        "_violation_type": e["violation_type"].to_numpy(),
        "_rule_window": e["_rule_window"].to_numpy(),
        "_decision_channel": e["_decision_channel"].to_numpy(),
    })


_APPEAL_REASONS = {
    "counterfeit": ["Product is genuine; distributor invoice attached", "Authorised reseller certificate available"],
    "ip_infringement": ["Brand name used descriptively only", "We hold a licence from the rights owner"],
    "misleading_description": ["Claim is supported by lab test", "Wording was flagged by keyword only; no medical claim made", "Description already corrected"],
    "prohibited_item": ["Item is not in the prohibited list for our market", "Wrong category mapping by system"],
    "fake_reviews": ["Reviews are from real customers; order IDs attached", "Promotion was platform-approved"],
    "transaction_fraud": ["Orders were a corporate bulk purchase", "Payment gateway error caused duplicates"],
    "price_manipulation": ["Price change was a scheduled campaign", "Typo in price corrected within one hour"],
    "unsafe_product": ["Safety certificate attached", "Batch recall already completed"],
    "restricted_category": ["Seller has category qualification", "Category was changed by bulk upload tool"],
    "off_platform_transaction": ["Contact info was from a customer message, not ours", "No off-platform payment occurred"],
}


def make_appeals(cfg, rng, enforcement):
    n = min(cfg.n("appeals"), len(enforcement))
    as_of = (_d64(cfg.as_of) + np.timedelta64(23, "h")).astype("datetime64[s]")
    wrongful = ~enforcement["_is_true"].to_numpy()
    tw = enforcement["enforcement_type"].map({"permanent_ban": 3, "temporary_suspension": 2.5, "fund_hold": 2, "product_restriction": 1.5, "listing_removal": 1, "warning": 0.3}).to_numpy()
    w = tw * np.where(wrongful, 6, 1) * np.where(enforcement["_rule_window"].to_numpy(), 1.5, 1)
    idx = np.sort(rng.choice(len(enforcement), size=n, replace=False, p=w / w.sum()))
    e = enforcement.iloc[idx]

    adate = e["enforcement_date"].to_numpy().astype("datetime64[s]") + ((0.5 + rng.exponential(4, n)) * 86400).astype("int64").astype("timedelta64[s]")
    adate = np.minimum(adate, as_of - np.timedelta64(1, "h"))
    dip = adate >= STAFFING_DIP_START.astype("datetime64[s]")
    review_days = rng.lognormal(np.log(5), 0.5, n) * np.where(dip, 1.8, 1.0)
    resolved = adate + (review_days * 86400).astype("int64").astype("timedelta64[s]") <= as_of

    wr = ~e["_is_true"].to_numpy()
    u = rng.random(n)
    decision = np.where(wr, np.select([u < 0.78, u < 0.88], ["overturned", "partially_overturned"], "upheld"),
                        np.select([u < 0.85, u < 0.93], ["upheld", "partially_overturned"], "overturned")).astype(object)
    decision[~resolved] = None
    status = np.where(resolved, "resolved", np.where(rng.random(n) < 0.5, "pending", "under_review"))
    reason = [_APPEAL_REASONS[t][rng.integers(len(_APPEAL_REASONS[t]))] for t in e["_violation_type"]]

    return pd.DataFrame({
        "appeal_id": [f"APL{i:05d}" for i in range(1, n + 1)],
        "seller_id": e["seller_id"].to_numpy(),
        "enforcement_id": e["enforcement_id"].to_numpy(),
        "appeal_date": adate,
        "appeal_reason": reason,
        "appeal_status": status,
        "reviewer_decision": decision,
        "_review_days": np.where(resolved, np.round(review_days, 2), np.nan),
    }).sort_values("appeal_date", kind="stable").reset_index(drop=True).assign(
        appeal_id=lambda d: [f"APL{i:05d}" for i in range(1, len(d) + 1)])


# ---------------------------------------------------------------------------
def make_operational_events(cfg, rng):
    n = cfg.n("operational_events")
    lo = np.full(n, _d64(cfg.activity_start)).astype("datetime64[s]")
    hi = np.full(n, _d64(cfg.as_of) + np.timedelta64(23, "h")).astype("datetime64[s]")
    ts = np.sort(_rand_between(rng, lo, hi, 0.9))
    procs = list(C.PROCESSES)
    proc = rng.choice(procs, size=n, p=[0.22, 0.10, 0.20, 0.14, 0.10, 0.08, 0.06, 0.10])
    team = np.array([C.PROCESSES[p][0] for p in proc], dtype=object)
    overflow = rng.random(n) < 0.08
    team[overflow] = rng.choice(C.TEAMS, size=overflow.sum())

    frac = (ts - lo).astype("int64") / max((hi[0] - lo[0]).astype("int64"), 1)  # 0..1 over the period
    automatable = np.isin(proc, ["listing_review", "violation_triage", "report_generation", "data_sync", "enforcement_execution"])
    p_auto = np.where(automatable, 0.15 + 0.40 * frac, 0.02 + 0.08 * frac)
    p_semi = np.where(automatable, 0.25, 0.20 + 0.15 * frac)
    u = rng.random(n)
    auto = np.where(u < p_auto, "automated", np.where(u < p_auto + p_semi, "semi_automated", "manual")).astype(object)

    base = np.array([C.PROCESSES[p][1] for p in proc], float)
    factor = pd.Series(auto).map({"automated": 0.25, "semi_automated": 0.6, "manual": 1.0}).to_numpy()
    surge = (ts >= STAFFING_DIP_START.astype("datetime64[s]")) & np.isin(proc, ["appeal_review", "investigation_case_work"])
    minutes = np.round(base * factor * rng.lognormal(0, 0.5, n) * np.where(surge, 1.6, 1.0), 1)
    sla_min = np.array([C.PROCESS_SLA_MIN[p] for p in proc])
    sla = np.where(minutes <= sla_min, "met", "breached")

    p_err = pd.Series(auto).map({"automated": 0.03, "semi_automated": 0.05, "manual": 0.08}).to_numpy()
    err = np.full(n, "none", dtype=object)
    has = rng.random(n) < p_err
    err[has] = rng.choice(C.ERROR_TYPES, size=has.sum(), p=[0.25, 0.15, 0.2, 0.12, 0.2, 0.08])

    return pd.DataFrame({
        "event_id": [f"E{i:07d}" for i in range(1, n + 1)],
        "event_timestamp": ts,
        "process_name": proc,
        "assigned_team": team,
        "processing_time": minutes,  # minutes
        "sla_status": sla,
        "automation_status": auto,
        "error_type": err,
    })


# ---------------------------------------------------------------------------
def finalise_statuses(cfg, sellers, products, enforcement, appeals, investigations, violations):
    """Apply appeal reversals and derive current seller / listing status."""
    enforcement = enforcement.copy()
    over = appeals.loc[appeals["reviewer_decision"] == "overturned", "enforcement_id"]
    enforcement.loc[enforcement["enforcement_id"].isin(over), "enforcement_status"] = "reversed"

    act = enforcement[enforcement["enforcement_status"] == "active"]
    banned = set(act.loc[act["enforcement_type"] == "permanent_ban", "seller_id"])
    susp = set(act.loc[act["enforcement_type"] == "temporary_suspension", "seller_id"]) - banned
    open_inv = investigations[investigations["investigation_status"].isin(["open", "in_progress", "escalated"])]
    under = set(violations.loc[violations["violation_id"].isin(open_inv["violation_id"]), "seller_id"]) - banned - susp

    sellers = sellers.copy()
    st = np.full(len(sellers), "active", dtype=object)
    sid = sellers["seller_id"].to_numpy()
    st[np.isin(sid, list(under)) & (sellers["_archetype"].to_numpy() != "normal")] = "under_review"
    st[np.isin(sid, list(susp))] = "suspended"
    st[np.isin(sid, list(banned))] = "banned"
    rng = np.random.default_rng(cfg.seed + 7)
    inactive = (st == "active") & (rng.random(len(st)) < 0.05)
    st[inactive] = "inactive"
    sellers["seller_status"] = st

    products = products.copy()
    rem = enforcement[(enforcement["enforcement_type"] == "listing_removal") & (enforcement["enforcement_status"] != "reversed")]
    rem_pids = violations.set_index("violation_id").loc[rem["violation_id"], "product_id"].unique()
    products.loc[products["product_id"].isin(rem_pids), "listing_status"] = "removed"
    products.loc[products["seller_id"].isin(banned), "listing_status"] = "removed"
    return sellers, products, enforcement


def generate_tables(cfg: C.GeneratorConfig) -> Tables:
    rng = np.random.default_rng(cfg.seed)
    sellers = make_sellers(cfg, rng)
    products = make_products(cfg, rng, sellers)
    transactions = make_transactions(cfg, rng, sellers, products)
    violations = make_violations(cfg, rng, sellers, products)
    investigators = make_investigators(rng)
    investigations = make_investigations(cfg, rng, violations, investigators)
    violations = resolve_violation_status(cfg, rng, violations, investigations)
    enforcement = make_enforcement(cfg, rng, violations)
    appeals = make_appeals(cfg, rng, enforcement)
    ops = make_operational_events(cfg, rng)
    sellers, products, enforcement = finalise_statuses(cfg, sellers, products, enforcement, appeals, investigations, violations)
    return Tables(sellers, products, transactions, violations, investigations, enforcement, appeals, ops, investigators)

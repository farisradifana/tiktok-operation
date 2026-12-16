"""Data architecture: what the governance data means, how it connects, and where it comes from.

Six layers: ontology, taxonomy, knowledge graph, semantic model, semantic layer, metadata.
Every policy, team and threshold shown here is fictional.
"""
from __future__ import annotations

import pandas as pd

from dashboard.components import charts as ch
from dashboard.components import tables as col
from dashboard.filters import SELLER_ID
from dashboard.metrics.catalog import METRICS
from dashboard.metrics.logic import compact, label, pct
from dashboard.metrics.semantic import BASES, RATE_METRICS
from dashboard.metrics.semantic import build as build_sql
from dashboard.styles import tokens as tk
from dashboard.web import view as v
from dashboard.web.graph import Graph, element

LAYERS = ["Ontology", "Taxonomy", "Knowledge graph", "Semantic model", "Semantic layer", "Metadata"]
SLUG = {x: x.lower().replace(" ", "-") for x in LAYERS}
OWNERS = {"sellers": "Seller Risk", "risk_scores": "Seller Risk", "products": "Product Compliance",
          "operational_events": "Ops Excellence", "ai_agent_executions": "AI Governance",
          "human_review_decisions": "AI Governance", "model_registry": "AI Governance",
          "ml_predictions": "AI Governance", "etl_file_log": "Data Platform", "etl_load_log": "Data Platform"}
RESTRICTED = ("name", "location", "description", "text", "rationale", "feedback", "note", "evidence", "reason")
RULE_TEXT = {
    "appeal_after_enforcement": "An appeal is filed on or after its enforcement date.",
    "investigation_end_after_start": "An investigation ends on or after it starts.",
    "enforcement_after_violation": "Enforcement happens on or after the violation it acts on.",
    "enforcement_has_violation": "Every enforcement action references a violation.",
    "product_belongs_to_seller": "Every product belongs to a known seller.",
    "confirmed_has_investigation": "A confirmed violation has an investigation.",
}


def args_ok(args: dict, tables: list[str] | None = None) -> dict:
    """Page parameters of this page, each checked against its allow-list (unknown values fall back to defaults)."""
    out = {"layer": args.get("layer") if args.get("layer") in SLUG.values() else "ontology"}
    base = args.get("base") if args.get("base") in BASES else next(iter(BASES))
    b = BASES[base]
    out["base"] = base
    out["metric"] = args.get("metric") if args.get("metric") in b.metrics else next(iter(b.metrics))
    out["dim"] = args.get("dim") if args.get("dim") in b.dims else next(iter(b.dims))
    out["kg"] = (args.get("kg") or "").strip().upper()[:6]
    out["table"] = args.get("table") or ""
    return out


def build(ctx: v.Ctx) -> dict:
    f = ctx.f
    a = args_ok(ctx.args)
    p = v.Page("Data architecture", "What does the governance data mean, how does it connect, and where does it come "
               "from?", f, compare=False)
    p.add(v.control("layer", "segmented", [(SLUG[x], x) for x in LAYERS], a["layer"], name="Layer", hidden_label=True))
    {"ontology": _ontology, "taxonomy": _taxonomy, "knowledge-graph": _knowledge, "semantic-model": _model,
     "semantic-layer": _semantic, "metadata": _metadata}[a["layer"]](ctx, p, a)
    return p.to_dict()


# ---- ontology --------------------------------------------------------------------------------------------------------


def _ontology(ctx: v.Ctx, p: v.Page, a: dict) -> None:
    g = Graph()
    names = {"RiskScore": "Risk score", "AgentRun": "AI agent run", "HumanReview": "Human review"}
    for s, o, t in [("Seller", "Product", "sells 1:N"), ("Seller", "Transaction", "receives 1:N"),
                    ("Product", "Transaction", "sold_in 1:N"), ("Product", "Violation", "flagged_by 1:N"),
                    ("Seller", "Violation", "commits 1:N"), ("Violation", "Investigation", "investigated_by 1:0..1"),
                    ("Investigator", "Investigation", "works 1:N"), ("Violation", "Enforcement", "results_in 1:0..1"),
                    ("Enforcement", "Appeal", "appealed_by 1:0..1"), ("Seller", "RiskScore", "scored_as 1:1"),
                    ("RiskScore", "AgentRun", "explained_by 1:N"), ("AgentRun", "HumanReview", "needs 1:0..1")]:
        g.node(s, names.get(s, s))
        g.node(o, names.get(o, o))
        g.edge(s, o, t)
    g.edge("HumanReview", "Enforcement", "approves", dashed=True)
    p.add(v.Card("Entities and relationships", help="Core governance entities with cardinality. Arrows read as "
                 "subject → predicate → object.").add(
        element(g, "Ontology of sellers, products, transactions, violations, investigations, enforcement, appeals, "
                   "risk scores, agent runs and human reviews.")))
    rules = ctx.data_by("ONTOLOGY_RULES")
    rules["rule_text"] = rules["rule"].map(RULE_TEXT)
    rules["status"] = rules["violations"].map(lambda x: "Holds" if x == 0 else "Exceptions")
    p.add(v.Card("Logical rules", help="Each rule is checked live against the warehouse. Exceptions are counted, not "
                 "repaired; synthetic data keeps a few on purpose for data-quality testing.").add(
        v.table(rules[["rule_text", "violations", "status"]], "Ontology rule checks with exception counts.",
                config={"rule_text": col.text("Rule", width="large"), "violations": col.number("Exceptions"),
                        "status": "Status"})))


# ---- taxonomy --------------------------------------------------------------------------------------------------------


def _taxonomy(ctx: v.Ctx, p: v.Page, a: dict) -> None:
    c1 = v.Card("Violation type and severity", help="Violations in the period: type (inner ring) by severity (outer "
                "ring).")
    tv = ctx.data("TAXONOMY_VIOLATIONS")
    c1.add(v.empty() if tv.empty else v.figure(ch.sunburst(tv, ["violation_type", "violation_severity"], "violations",
                                                           colors=tk.RISK), "Violation taxonomy by type and severity."))
    c2 = v.Card("Product category and policy risk", help="Listings by product category and fictional policy risk "
                "category.")
    tp = ctx.data("TAXONOMY_PRODUCTS")
    if tp.empty:
        c2.add(v.empty())
    else:
        pv = tp.pivot_table(index="product_category", columns="policy_risk_category", values="listings", aggfunc="sum",
                            fill_value=0)
        pv = pv[[c for c in ("low", "medium", "high", "restricted") if c in pv]]
        c2.add(v.figure(ch.heatmap(pv), "Listings by product category and policy risk."))
    p.row(c1, c2)

    ladder = pd.DataFrame({"level": range(1, 7), "action": ["warning", "listing_removal", "product_restriction",
                                                            "fund_hold", "temporary_suspension", "permanent_ban"]})
    ladder["action"] = ladder["action"].map(label)
    ladder["human_approval"] = ladder["level"] >= 4
    c1 = v.Card("Enforcement severity", help="Fictional enforcement ladder, mildest first. Actions from level 4 always "
                "need a human approver; AI may recommend them but never executes them.").add(
        v.table(ladder, "Enforcement ladder with human-approval requirement.",
                config={"level": "Level", "action": "Action", "human_approval": col.check("Human approval")}))
    rd = ctx.data("RISK_DISTRIBUTION")
    cnt = rd.groupby("review_priority")["sellers"].sum() if not rd.empty else pd.Series(dtype=int)
    prio = pd.DataFrame({"priority": ["P1", "P2", "P3", "P4"], "rule": [
        "Rule category critical", "Rule category high, or ML flag plus anomaly",
        "Rule category medium, ML flag or anomaly", "Everything else"]})
    prio["sellers"] = prio["priority"].map(cnt).fillna(0).astype(int)
    c2 = v.Card("Review priority", help="Priority assigned by the risk engine (docs/RISK_ML.md).").add(
        v.table(prio, "Review priority definitions and seller counts.",
                config={"priority": "Priority", "rule": col.text("Rule", width="medium"), "sellers": col.number("Sellers")}))
    p.row(c1, c2)


# ---- knowledge graph -------------------------------------------------------------------------------------------------


def _knowledge(ctx: v.Ctx, p: v.Page, a: dict) -> None:
    raw = a["kg"] or ctx.f.seller or "S00025"
    p.add(v.control("kg", "text", None, raw, name="Seller ID", max_chars=6,
                    help="Graph of the seller's latest 12 violations and what followed."))
    if not SELLER_ID.match(raw):
        p.add(v.note("Use a seller ID like S00025"))
        return
    kg = ctx.data_by("KNOWLEDGE_GRAPH", sid=raw)
    if kg.empty:
        p.add(v.empty("No violations for this seller"))
        return
    g, triples = Graph(), []

    def link(s: str, pred: str, o: str) -> None:
        g.edge(s, o, pred)
        triples.append((s, pred, o))

    s = g.node(raw, raw, "seller")
    for r in kg.itertuples():
        vi = g.node(r.violation_id, f"{r.violation_id}\n{label(r.violation_type)} · {r.violation_severity}", "violation")
        if pd.notna(r.product_id):
            pr = g.node(r.product_id, f"{r.product_id}\n{label(r.product_category)}", "product")
            link(s, "sells", pr)
            link(pr, "flagged_by", vi)
        else:
            link(s, "commits", vi)
        if pd.notna(r.investigation_id):
            inv = g.node(r.investigation_id, f"{r.investigation_id}\n{label(r.investigation_result)}", "investigation")
            link(vi, "investigated_by", inv)
        if pd.notna(r.enforcement_id):
            en = g.node(r.enforcement_id, f"{r.enforcement_id}\n{label(r.enforcement_type)}", "enforcement")
            link(inv if pd.notna(r.investigation_id) else vi, "results_in", en)
            if pd.notna(r.appeal_id):
                ap = g.node(r.appeal_id, f"{r.appeal_id}\n{label(r.reviewer_decision)}", "appeal")
                link(en, "appealed_by", ap)
    p.add(v.Card(f"Knowledge graph · {raw}", help="Triples subject → predicate → object for the seller's latest 12 "
                 "violations.").add(element(g, f"Knowledge graph of seller {raw}: products, violations, "
                                               "investigations, enforcement and appeals.")))
    p.add(v.Card("Triples").add(v.table(pd.DataFrame(list(dict.fromkeys(triples)), columns=["subject", "predicate", "object"]),
                                        f"Knowledge graph triples of {raw}.", height=280)))


# ---- semantic model ----------------------------------------------------------------------------------------------------


def _model(ctx: v.Ctx, p: v.Page, a: dict) -> None:
    cat = pd.DataFrame([vars(m) for m in METRICS.values()])
    cat["page"] = cat["page"].map(label)
    p.add(v.Card("Metric catalog", help="One definition, formula, direction, source and owner per metric. The "
                 "dashboard reads every tooltip from this catalog. Owners are fictional teams.").add(
        v.table(cat[["name", "page", "definition", "formula", "unit", "direction", "source", "owner"]],
                "Metric catalog with definitions and owners.", height=560, config={
                    "name": "Metric", "page": "Page", "definition": col.text("Definition", width="large"),
                    "formula": "Formula", "unit": "Unit",
                    "direction": col.text("Better", help="up: higher is better; down: lower is better"),
                    "source": "Source", "owner": "Owner"})))


# ---- semantic layer ----------------------------------------------------------------------------------------------------


def _semantic(ctx: v.Ctx, p: v.Page, a: dict) -> None:
    base, metric, dim = a["base"], a["metric"], a["dim"]
    b = BASES[base]
    p.add({"kind": "controls", "items": [
        v.control("base", "select", [(k, x.name) for k, x in BASES.items()], base, name="Data set"),
        v.control("metric", "select", [(k, label(k)) for k in b.metrics], metric, name="Metric"),
        v.control("dim", "select", [(k, label(k)) for k in b.dims], dim, name="Dimension")]})
    res = ctx.store.semantic(base, metric, dim, ctx.f.params())
    c = v.Card(f"{label(metric)} by {label(dim).lower()}", help=f"Composed from allow-listed parts of the "
               f"{b.name.lower()} data set (owner: {b.owner}); filter values are bound parameters.")
    if res.empty:
        c.add(v.empty())
    else:
        rate = metric in RATE_METRICS
        if dim == "month":
            fig = ch.lines(res, "dimension", [("value", label(metric), tk.ACCENT)], fmt=".1%" if rate else ",.1f")
        else:
            res["dimension"] = res["dimension"].astype(str)
            fig = ch.bar_h(res, "dimension", "value", text=[pct(x) if rate else compact(x) for x in res["value"]],
                           hover="%{y}: %{x:.1%}" if rate else "%{y}: %{x:,.1f}")
        c.add(v.figure(fig, f"{label(metric)} by {label(dim).lower()}."))
    p.add(c)
    p.add(v.code(build_sql(base, metric, dim)))


# ---- metadata ------------------------------------------------------------------------------------------------------------


def _metadata(ctx: v.Ctx, p: v.Page, a: dict) -> None:
    tables = ctx.data_by("TABLE_ROWS")
    base_tables = tables[tables["kind"] == "table"]["table_name"].tolist()
    t = a["table"] if a["table"] in base_tables else ("violations" if "violations" in base_tables else base_tables[0])
    tables["owner"] = tables["table_name"].map(OWNERS).fillna("Trust & Safety Analytics")
    c1 = v.Card("Tables and views", help="Approximate row counts from the catalog statistics.").add(
        v.table(tables, "Governance tables and views with owners.", height=420, config={
            "table_name": "Name", "approx_rows": col.number("Rows (approx.)"), "kind": "Kind", "owner": "Owner"}))
    prof = ctx.store.profile(t)
    prof["classification"] = prof["column"].map(
        lambda c: "Restricted (synthetic)" if any(w in c for w in RESTRICTED) else
        ("Lineage" if c in ("source_file", "source_ref", "etl_batch_id", "loaded_at", "dq_flags") else "Internal"))
    c2 = v.Card(f"{t} · {compact(int(prof['rows'].iloc[0]))} rows", help="Live profile: null share, distinct values, "
                "range. Classification is a naming rule; all data is synthetic.")
    c2.add(v.control("table", "select", [(x, x) for x in base_tables], t, name="Table to profile"),
           v.table(prof.drop(columns=["rows"]), f"Column profile of {t}.", height=360, config={
               "column": "Column", "type": "Type",
               "null_share": col.progress("Null", min_value=0.0, max_value=1.0, format="percent"),
               "distinct": "Distinct", "min": "Min", "max": "Max", "classification": "Class"}))
    p.row(c1, c2, widths=[2, 3])

    files = ctx.data_by("ETL_FILES")
    c = v.Card("Lineage", help="Raw file → ETL batch → table, for the batch behind the current data date. Edge labels "
               "are file counts.")
    if files.empty:
        c.add(v.empty("No ETL batch logged"))
    else:
        batch = str(files["etl_batch_id"].iloc[0])
        files["fmt"] = files["detected_format"].fillna("unknown")
        gx = files.assign(entity=files["entities"].fillna("(not loaded)").str.split(",")).explode("entity")
        agg = gx.groupby(["fmt", "entity"]).size().reset_index(name="n")
        g = Graph()
        g.node("batch", batch, "batch")
        for fmt_, n in agg.groupby("fmt")["n"].sum().items():
            g.node(f"fmt:{fmt_}", f"{fmt_} files", "file")
            g.edge(f"fmt:{fmt_}", "batch", str(n))
        for ent in agg["entity"].unique():
            g.node(f"tbl:{ent}", str(ent))
            g.edge("batch", f"tbl:{ent}")
        c.add(element(g, f"Lineage from raw file formats through ETL batch {batch} to governance tables."),
              v.table(files.drop(columns=["fmt"]), "ETL file log of the current batch.", height=260, config={
                  "etl_batch_id": None, "file": "File", "detected_format": "Format", "condition": "Condition",
                  "role": "Role", "handler": "Handler", "entities": "Tables", "status": "Status",
                  "rows_extracted": "Extracted", "rows_good": "Good", "rows_rejected": "Rejected",
                  "rows_duplicate": "Duplicate", "format_mismatch": col.check("Format mismatch")}))
    p.add(c)

    c1 = v.Card("Data quality flags", help="Rows carrying a data-quality flag set by the ETL, by table and flag.")
    dq = ctx.data_by("DQ_FLAGS")
    if dq.empty:
        c1.add(v.empty("No flagged rows", "check"))
    else:
        dq["key"] = dq["tbl"] + " · " + dq["dq_flags"]
        c1.add(v.figure(ch.bar_h(dq, "key", "rows", text=[compact(x) for x in dq["rows"]], labels=False,
                                 hover="%{y}: %{x:,} rows"), "Rows with data-quality flags by table and flag."))
    loads = ctx.data_by("ETL_LOADS")
    for k in ("started_at", "finished_at"):
        if k in loads:
            loads[k] = pd.to_datetime(loads[k], utc=True)
    c2 = v.Card("Load history", help="Latest ETL loads.").add(v.table(loads, "Latest ETL loads.", config={
        "etl_batch_id": "Batch", "mode": "Mode", "status": "Status", "table_counts": None,
        "started_at": col.datetime("Started", format="D MMM YYYY HH:mm"),
        "finished_at": col.datetime("Finished", format="D MMM YYYY HH:mm")}))
    p.row(c1, c2)


DRILLS: dict = {}

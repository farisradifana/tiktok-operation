"""Data architecture: what the governance data means, how it connects, and where it comes from.

Six layers: ontology, taxonomy, knowledge graph, semantic model, semantic layer, metadata.
Every policy, team and threshold shown here is fictional.
"""
import pandas as pd
import streamlit as st

from dashboard.components import charts as ch
from dashboard.components import ui
from dashboard.filters import SELLER_ID
from dashboard.metrics.catalog import METRICS
from dashboard.metrics.logic import compact, label, pct
from dashboard.metrics.semantic import BASES, RATE_METRICS, build
from dashboard.queries.loaders import DataUnavailable, profile, semantic
from dashboard.styles import tokens as tk

f = ui.filters()
ui.header("Data architecture", "What does the governance data mean, how does it connect, and where does it come "
          "from?", f, compare=False)

LAYERS = ["Ontology", "Taxonomy", "Knowledge graph", "Semantic model", "Semantic layer", "Metadata"]
layer = st.segmented_control("Layer", LAYERS, default="Ontology", required=True, key="layer", bind="query-params",
                             label_visibility="collapsed")

ENTITY = 'node [shape=box, style="rounded,filled", fillcolor="#eef1fc", color="#3e63dd", fontname="Helvetica", fontsize=11];'
EDGE = 'edge [color="#9aa0ab", fontname="Helvetica", fontsize=9, fontcolor="#66666d"];'

# ---- ontology ------------------------------------------------------------------------------------------------------------
if layer == "Ontology":
    with ui.card("Entities and relationships", help="Core governance entities with cardinality. Arrows read as "
                 "subject → predicate → object."):
        dot = f"""digraph G {{ rankdir=LR; bgcolor="transparent"; {ENTITY} {EDGE}
          Seller -> Product [label="sells 1:N"]; Seller -> Transaction [label="receives 1:N"];
          Product -> Transaction [label="sold_in 1:N"]; Product -> Violation [label="flagged_by 1:N"];
          Seller -> Violation [label="commits 1:N"]; Violation -> Investigation [label="investigated_by 1:0..1"];
          Investigator -> Investigation [label="works 1:N"]; Violation -> Enforcement [label="results_in 1:0..1"];
          Enforcement -> Appeal [label="appealed_by 1:0..1"]; Seller -> RiskScore [label="scored_as 1:1"];
          RiskScore -> AgentRun [label="explained_by 1:N"]; AgentRun -> HumanReview [label="needs 1:0..1"];
          HumanReview -> Enforcement [label="approves", style=dashed];
          RiskScore [label="Risk score"]; AgentRun [label="AI agent run"]; HumanReview [label="Human review"]; }}"""
        st.graphviz_chart(dot, width="stretch", alt="Ontology of sellers, products, transactions, violations, "
                          "investigations, enforcement, appeals, risk scores, agent runs and human reviews.")
    rules = ui.data_by("ONTOLOGY_RULES")
    text = {
        "appeal_after_enforcement": "An appeal is filed on or after its enforcement date.",
        "investigation_end_after_start": "An investigation ends on or after it starts.",
        "enforcement_after_violation": "Enforcement happens on or after the violation it acts on.",
        "enforcement_has_violation": "Every enforcement action references a violation.",
        "product_belongs_to_seller": "Every product belongs to a known seller.",
        "confirmed_has_investigation": "A confirmed violation has an investigation.",
    }
    rules["rule_text"] = rules["rule"].map(text)
    rules["status"] = rules["violations"].map(lambda v: "Holds" if v == 0 else "Exceptions")
    with ui.card("Logical rules", help="Each rule is checked live against the warehouse. Exceptions are counted, not "
                 "repaired; synthetic data keeps a few on purpose for data-quality testing."):
        ui.table(rules[["rule_text", "violations", "status"]], "Ontology rule checks with exception counts.",
                 "da_rules", config={"rule_text": st.column_config.TextColumn("Rule", width="large"),
                                     "violations": st.column_config.NumberColumn("Exceptions"), "status": "Status"})

# ---- taxonomy ------------------------------------------------------------------------------------------------------------
elif layer == "Taxonomy":
    a, b = st.columns(2)
    with a, ui.card("Violation type and severity", help="Violations in the period: one bar per violation type, split "
                    "by severity from low to critical. Longest bar on top."):
        tv = ui.data("TAXONOMY_VIOLATIONS", f)
        if tv.empty:
            ui.empty()
        else:
            sev = [s for s in tk.RISK if s in set(tv["violation_severity"])]
            pv = tv.pivot_table(index="violation_type", columns="violation_severity", values="violations",
                                aggfunc="sum", fill_value=0).reindex(columns=sev, fill_value=0)
            pv = pv.loc[pv.sum(axis=1).sort_values().index].reset_index()  # Plotly draws the first row at the bottom
            pv["type"] = pv["violation_type"].map(lambda c: ch.wrap(label(c), 12))
            fig = ch.stacked(pv, "type", [(s, label(s), tk.RISK[s]) for s in sev], horizontal=True,
                             height=max(260, 44 * len(pv) + 70))
            fig.update_yaxes(showgrid=False, type="category")
            # Legend reads low to critical, like the segments. Type labels wrap onto two lines so the plot area, and
            # with it the legend, is wide enough for all four severities on one line.
            fig.update_layout(legend=dict(traceorder="normal"))
            ui.chart(fig, "Violations by type, stacked by severity.", "da_type_sev")
    with b, ui.card("Product category and policy risk", help="Listings by product category and fictional policy "
                    "risk category."):
        tp = ui.data("TAXONOMY_PRODUCTS", f)
        if tp.empty:
            ui.empty()
        else:
            pv = tp.pivot_table(index="product_category", columns="policy_risk_category", values="listings",
                                aggfunc="sum", fill_value=0)
            pv = pv[[c for c in ("low", "medium", "high", "restricted") if c in pv]]
            ui.chart(ch.heatmap(pv), "Listings by product category and policy risk.", "da_prod")
    a, b = st.columns(2)
    with a, ui.card("Enforcement severity", help="Fictional enforcement ladder, mildest first. Actions from level 4 "
                    "always need a human approver; AI may recommend them but never executes them."):
        ladder = pd.DataFrame({"level": range(1, 7), "action": ["warning", "listing_removal", "product_restriction",
                                                                "fund_hold", "temporary_suspension", "permanent_ban"]})
        ladder["action"] = ladder["action"].map(label)
        ladder["human_approval"] = ladder["level"] >= 4
        ui.table(ladder, "Enforcement ladder with human-approval requirement.", "da_ladder", config={
            "level": "Level", "action": "Action", "human_approval": st.column_config.CheckboxColumn("Human approval")})
    with b, ui.card("Review priority", help="Priority assigned by the risk engine (docs/RISK_ML.md)."):
        rd = ui.data("RISK_DISTRIBUTION", f)
        cnt = rd.groupby("review_priority")["sellers"].sum()
        prio = pd.DataFrame({"priority": ["P1", "P2", "P3", "P4"], "rule": [
            "Rule category critical", "Rule category high, or ML flag plus anomaly",
            "Rule category medium, ML flag or anomaly", "Everything else"]})
        prio["sellers"] = prio["priority"].map(cnt).fillna(0).astype(int)
        ui.table(prio, "Review priority definitions and seller counts.", "da_prio",
                 config={"priority": "Priority", "rule": st.column_config.TextColumn("Rule", width="medium"),
                         "sellers": st.column_config.NumberColumn("Sellers", format="localized")})

# ---- knowledge graph -------------------------------------------------------------------------------------------------------
elif layer == "Knowledge graph":
    raw = (st.text_input("Seller ID", value=f.seller or "S00025", max_chars=6, key="kg_seller",
                         help="Graph of the seller's latest 12 violations and what followed.") or "").strip().upper()
    if not SELLER_ID.match(raw):
        st.caption(":material/error: Use a seller ID like S00025")
        st.stop()
    kg = ui.data_by("KNOWLEDGE_GRAPH", sid=raw)
    if kg.empty:
        ui.empty("No violations for this seller")
        st.stop()
    triples, nodes = [], {}

    def node(i: str, text: str, kind: str) -> str:
        nodes[i] = (text, kind)
        return i

    s = node(raw, raw, "seller")
    for r in kg.itertuples():
        v = node(r.violation_id, f"{r.violation_id}\\n{label(r.violation_type)} · {r.violation_severity}", "violation")
        if pd.notna(r.product_id):
            p = node(r.product_id, f"{r.product_id}\\n{label(r.product_category)}", "product")
            triples += [(s, "sells", p), (p, "flagged_by", v)]
        else:
            triples.append((s, "commits", v))
        if pd.notna(r.investigation_id):
            i = node(r.investigation_id, f"{r.investigation_id}\\n{label(r.investigation_result)}", "investigation")
            triples.append((v, "investigated_by", i))
        if pd.notna(r.enforcement_id):
            e = node(r.enforcement_id, f"{r.enforcement_id}\\n{label(r.enforcement_type)}", "enforcement")
            triples.append(((i if pd.notna(r.investigation_id) else v), "results_in", e))
            if pd.notna(r.appeal_id):
                a_ = node(r.appeal_id, f"{r.appeal_id}\\n{label(r.reviewer_decision)}", "appeal")
                triples.append((e, "appealed_by", a_))
    fill = {"seller": "#3e63dd", "product": "#eef1fc", "violation": "#fbeed2", "investigation": "#eef1fc",
            "enforcement": "#f6dcdd", "appeal": "#f1f1ef"}
    lines = [f'"{k}" [label="{t}", fillcolor="{fill[kind]}"{", fontcolor=white" if kind == "seller" else ""}];'
             for k, (t, kind) in nodes.items()]
    edges = [f'"{a_}" -> "{b_}" [label="{p_}"];' for a_, p_, b_ in dict.fromkeys(triples)]
    dot = "digraph G { rankdir=LR; bgcolor=\"transparent\"; " + ENTITY + EDGE + " ".join(lines + edges) + " }"
    with ui.card(f"Knowledge graph · {raw}", help="Triples subject → predicate → object for the seller's latest 12 "
                 "violations."):
        st.graphviz_chart(dot, width="stretch", alt=f"Knowledge graph of seller {raw}: products, violations, "
                          "investigations, enforcement and appeals.")
    with ui.card("Triples"):
        ui.table(pd.DataFrame(list(dict.fromkeys(triples)), columns=["subject", "predicate", "object"]),
                 f"Knowledge graph triples of {raw}.", "da_triples", height=280)

# ---- semantic model ---------------------------------------------------------------------------------------------------------
elif layer == "Semantic model":
    with ui.card("Metric catalog", help="One definition, formula, direction, source and owner per metric. The "
                 "dashboard reads every tooltip from this catalog. Owners are fictional teams."):
        cat = pd.DataFrame([vars(m) for m in METRICS.values()])
        cat["page"] = cat["page"].map(label)
        ui.table(cat[["name", "page", "definition", "formula", "unit", "direction", "source", "owner"]],
                 "Metric catalog with definitions and owners.", "da_catalog", height=560, config={
                     "name": "Metric", "page": "Page", "definition": st.column_config.TextColumn("Definition", width="large"),
                     "formula": "Formula", "unit": "Unit",
                     "direction": st.column_config.TextColumn("Better", help="up: higher is better; down: lower is better"),
                     "source": "Source", "owner": "Owner"})

# ---- semantic layer ----------------------------------------------------------------------------------------------------------
elif layer == "Semantic layer":
    with st.container(horizontal=True, gap="small", vertical_alignment="bottom"):
        base = st.selectbox("Data set", list(BASES), format_func=lambda k: BASES[k].name, key="sl_base")
        b = BASES[base]
        metric = st.selectbox("Metric", list(b.metrics), format_func=label, key=f"sl_metric_{base}")
        dim = st.selectbox("Dimension", list(b.dims), format_func=label, key=f"sl_dim_{base}")
    try:
        res = semantic(base, metric, dim, f.params())
    except DataUnavailable:
        ui.unavailable()
    with ui.card(f"{label(metric)} by {label(dim).lower()}", help=f"Composed from allow-listed parts of the "
                 f"{b.name.lower()} data set (owner: {b.owner}); filter values are bound parameters."):
        if res.empty:
            ui.empty()
        else:
            rate = metric in RATE_METRICS
            if dim == "month":
                fig = ch.lines(res, "dimension", [("value", label(metric), tk.ACCENT)], fmt=".1%" if rate else ",.1f")
            else:
                res["dimension"] = res["dimension"].astype(str)
                fig = ch.bar_h(res, "dimension", "value", text=[pct(v) if rate else compact(v) for v in res["value"]],
                               hover="%{y}: %{x:.1%}" if rate else "%{y}: %{x:,.1f}")
            ui.chart(fig, f"{label(metric)} by {label(dim).lower()}.", "sl_chart")
    with st.expander("Generated SQL", icon=":material/code:"):
        st.code(build(base, metric, dim), language="sql")

# ---- metadata -------------------------------------------------------------------------------------------------------------------
else:
    tables = ui.data_by("TABLE_ROWS")
    owners = {"sellers": "Seller Risk", "risk_scores": "Seller Risk", "products": "Product Compliance",
              "operational_events": "Ops Excellence", "ai_agent_executions": "AI Governance",
              "human_review_decisions": "AI Governance", "model_registry": "AI Governance",
              "ml_predictions": "AI Governance", "etl_file_log": "Data Platform", "etl_load_log": "Data Platform"}
    restricted = ("name", "location", "description", "text", "rationale", "feedback", "note", "evidence", "reason")
    base_tables = tables[tables["kind"] == "table"]["table_name"].tolist()
    a, b = st.columns([2, 3])
    with a, ui.card("Tables and views", help="Approximate row counts from the catalog statistics."):
        tables["owner"] = tables["table_name"].map(owners).fillna("Trust & Safety Analytics")
        ui.table(tables, "Governance tables and views with owners.", "md_tables", height=420, config={
            "table_name": "Name", "approx_rows": st.column_config.NumberColumn("Rows (approx.)"), "kind": "Kind",
            "owner": "Owner"})
    with b:
        t = st.selectbox("Table to profile", base_tables, index=base_tables.index("violations")
                         if "violations" in base_tables else 0, key="md_table")
        try:
            prof = profile(t)
        except DataUnavailable:
            ui.unavailable()
        prof["classification"] = prof["column"].map(
            lambda c: "Restricted (synthetic)" if any(w in c for w in restricted) else
            ("Lineage" if c in ("source_file", "source_ref", "etl_batch_id", "loaded_at", "dq_flags") else "Internal"))
        with ui.card(f"{t} · {compact(int(prof['rows'].iloc[0]))} rows", help="Live profile: null share, distinct "
                     "values, range. Classification is a naming rule; all data is synthetic."):
            ui.table(prof.drop(columns=["rows"]), f"Column profile of {t}.", "md_profile", height=360, config={
                "column": "Column", "type": "Type",
                "null_share": st.column_config.ProgressColumn("Null", min_value=0.0, max_value=1.0, format="percent"),
                "distinct": "Distinct", "min": "Min", "max": "Max", "classification": "Class"})

    files = ui.data_by("ETL_FILES")
    with ui.card("Lineage", help="Raw file → ETL batch → table, for the batch behind the current data date. Edge "
                 "labels are file counts."):
        if files.empty:
            ui.empty("No ETL batch logged")
        else:
            batch = files["etl_batch_id"].iloc[0]
            files["fmt"] = files["detected_format"].fillna("unknown")
            g = files.assign(entity=files["entities"].fillna("(not loaded)").str.split(",")).explode("entity")
            agg = g.groupby(["fmt", "entity"]).size().reset_index(name="n")
            lines = [f'"fmt:{r.fmt}" -> "batch" [label="{r.n}"]; "batch" -> "tbl:{r.entity}";' for r in agg.itertuples()]
            fmts = [f'"fmt:{x}" [label="{x} files", fillcolor="#f1f1ef", color="#9aa0ab"];' for x in agg["fmt"].unique()]
            tbls = [f'"tbl:{x}" [label="{x}"];' for x in agg["entity"].unique()]
            dot = ("digraph G { rankdir=LR; bgcolor=\"transparent\"; " + ENTITY + EDGE + " ".join(fmts + tbls) +
                   f' "batch" [label="{batch}", fillcolor="#3e63dd", fontcolor=white]; ' + " ".join(dict.fromkeys(lines)) + " }")
            st.graphviz_chart(dot, width="stretch", alt=f"Lineage from raw file formats through ETL batch {batch} to "
                              "governance tables.")
            ui.table(files.drop(columns=["fmt"]), "ETL file log of the current batch.", "md_files", height=260, config={
                "etl_batch_id": None, "file": "File", "detected_format": "Format", "condition": "Condition",
                "role": "Role", "handler": "Handler", "entities": "Tables", "status": "Status",
                "rows_extracted": "Extracted", "rows_good": "Good", "rows_rejected": "Rejected",
                "rows_duplicate": "Duplicate", "format_mismatch": st.column_config.CheckboxColumn("Format mismatch")})

    a, b = st.columns(2)
    with a, ui.card("Data quality flags", help="Rows carrying a data-quality flag set by the ETL, by table and flag."):
        dq = ui.data_by("DQ_FLAGS")
        if dq.empty:
            ui.empty("No flagged rows", ":material/check_circle:")
        else:
            dq["key"] = dq["tbl"] + " · " + dq["dq_flags"]
            ui.chart(ch.bar_h(dq, "key", "rows", text=[compact(v) for v in dq["rows"]], labels=False,
                              hover="%{y}: %{x:,} rows"), "Rows with data-quality flags by table and flag.", "md_dq")
    with b, ui.card("Load history", help="Latest ETL loads."):
        ui.table(ui.data_by("ETL_LOADS"), "Latest ETL loads.", "md_loads", config={
            "etl_batch_id": "Batch", "mode": "Mode", "status": "Status", "table_counts": None,
            "started_at": st.column_config.DatetimeColumn("Started", format="D MMM YYYY HH:mm"),
            "finished_at": st.column_config.DatetimeColumn("Finished", format="D MMM YYYY HH:mm")})

"""ETL orchestration: classify -> route -> extract -> standardise -> dedup -> validate -> reconcile -> write.

Output layout (all under the data root, owned by the ETL):
  classified/<format>/<file>        copies of raw files grouped by detected format
  good-data/<entity>.parquet         validated rows + dq_flags + lineage (source_file, source_ref, etl_batch_id)
  rejected/<entity>.parquet          rows that failed validation or reconciliation, with reject_reason
  duplicates/<entity>.parquet        removed duplicates and which record was kept
  ml_holdout/<table>.parquet         ground-truth labels for model evaluation only (never features)
  quarantine/<file> + quarantine_log.csv   files that could not be processed safely
  etl_logs/etl_execution_log.csv     one row per file per run (appended)
  data_quality_reports/dq_report_<batch>.{md,json}
  etl_registry.json                  sha256 per raw file of the last successful run (skip unchanged input)
"""
from __future__ import annotations

import json
import logging
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import clean
from .classify import FileInfo, classify
from .documents import extract_document, ocr_available
from .extract import DOCUMENT_FORMATS, ENTITY_COLUMNS, SOURCES, Extracted, match_source
from .schemas import SPECS

log = logging.getLogger("etl")
OWNED_DIRS = ["classified", "good-data", "rejected", "duplicates", "ml_holdout", "quarantine"]
ENTITY_ORDER = ["sellers", "products", "transactions", "violations", "investigations", "enforcement", "appeals",
                "operational_events", "investigators", "seller_kyc_checks", "seller_watchlist", "seller_notes",
                "ref_violation_type", "ref_sla_target", "ml_holdout_seller_labels", "ml_holdout_violation_labels"]
LOG_COLUMNS = ["etl_batch_id", "file", "sha256", "size_bytes", "ext_format", "detected_format", "format_mismatch", "condition",
               "role", "handler", "entities", "status", "rows_extracted", "rows_good", "rows_rejected", "rows_duplicate",
               "started_at", "finished_at", "duration_ms", "message"]


@dataclass
class FileRun:
    info: FileInfo
    role: str = ""
    handler: str = ""
    entities: list = field(default_factory=list)
    status: str = "pending"
    rows_extracted: int = 0
    message: str = ""
    started: datetime | None = None
    finished: datetime | None = None


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _str_frame(df: pd.DataFrame) -> pd.DataFrame:
    """Rejected/duplicate rows can hold unparseable values: store every column as text."""
    out = df.drop(columns=[c for c in ("_prio", "_order") if c in df]).copy()
    for c in out.columns:
        out[c] = out[c].map(lambda x: None if x is None or (isinstance(x, float) and pd.isna(x)) or x is pd.NaT else str(x))
    return out


def _finalise(df: pd.DataFrame, entity: str, batch: str) -> pd.DataFrame:
    out = df[ENTITY_COLUMNS[entity]].copy()
    out["dq_flags"] = df["_issues"].map(lambda s: ";".join(sorted({x for x in str(s).split(";") if x})) or None)
    out["source_file"] = df["source_file"].values
    out["source_ref"] = df["source_ref"].values
    out["etl_batch_id"] = batch
    return out


def run(raw_dir: Path, data_dir: Path, as_of: pd.Timestamp | None = None, force: bool = False) -> dict:
    t0 = time.time()
    as_of = (as_of or pd.Timestamp(_now().date())).normalize()
    batch = "etl_" + _now().strftime("%Y%m%dT%H%M%SZ")
    files = sorted(p for p in raw_dir.iterdir() if p.is_file())
    if not files:
        raise SystemExit(f"no files in {raw_dir}")
    runs = [FileRun(classify(p)) for p in files]
    registry_path = data_dir / "etl_registry.json"
    current = {r.info.file: r.info.sha256 for r in runs}
    if not force and registry_path.exists() and (data_dir / "good-data").exists():
        prev = json.loads(registry_path.read_text(encoding="utf-8"))
        if prev.get("files") == current and prev.get("as_of") == str(as_of.date()):
            log.info("no input changes since %s; nothing to do (use --force to rebuild)", prev.get("etl_batch_id"))
            return {"etl_batch_id": prev.get("etl_batch_id"), "status": "unchanged", "files": len(files)}

    for d in OWNED_DIRS:  # full rebuild of ETL-owned outputs; raw-data is never modified
        p = data_dir / d
        if p.exists():
            shutil.rmtree(p)
        p.mkdir(parents=True)
    (data_dir / "etl_logs").mkdir(parents=True, exist_ok=True)
    (data_dir / "data_quality_reports").mkdir(parents=True, exist_ok=True)

    extracted: dict[str, list[pd.DataFrame]] = {e: [] for e in ENTITY_ORDER}
    pre_rejected: dict[str, list[pd.DataFrame]] = {e: [] for e in ENTITY_ORDER}
    documents, chunks, quarantine = [], [], []
    prio = {s.pattern: i for i, s in enumerate(SOURCES)}
    can_ocr = ocr_available()

    for order, (path, fr) in enumerate(zip(files, runs, strict=True)):
        fr.started = _now()
        info = fr.info
        dest = data_dir / "classified" / info.detected_format / path.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)
        spec = match_source(path.name)
        try:
            if info.condition == "empty":
                fr.role, fr.status, fr.message = "empty", "skipped_empty", info.note or "empty file"
            elif info.condition in ("corrupted", "unsupported") or (info.condition == "encrypted") \
                    or (info.condition == "image_only" and not can_ocr):
                reason = {"image_only": "needs OCR; tesseract is not installed"}.get(info.condition, info.note)
                fr.role, fr.status, fr.message = "quarantine", "quarantined", f"{info.condition}: {reason}"
            elif spec and info.detected_format in spec.formats:
                fr.role, fr.handler = spec.role, getattr(spec.handler, "__name__", "archive_only")
                if spec.handler is None:
                    fr.status, fr.message = "archived", "derived summary report: kept in classified/, not loaded (metrics are recomputed from source)"
                else:
                    for ex in spec.handler(path):
                        ex: Extracted
                        df = ex.df.assign(_prio=prio[spec.pattern], _order=range(order * 10_000_000, order * 10_000_000 + len(ex.df)))
                        extracted[ex.entity].append(df)
                        if len(ex.rejected):
                            pre_rejected[ex.entity].append(ex.rejected)
                        fr.entities.append(ex.entity)
                        fr.rows_extracted += len(ex.df) + len(ex.rejected)
                    fr.status = "loaded"
            elif spec:
                fr.role, fr.status = "quarantine", "quarantined"
                fr.message = f"format {info.detected_format} not accepted for source {spec.pattern}"
            elif info.detected_format in DOCUMENT_FORMATS:
                fr.role, fr.handler = "document", "extract_document"
                rec, ch = extract_document(path, info.detected_format, info.sha256)
                rec["etl_batch_id"] = batch
                documents.append(rec)
                chunks.extend(ch)
                fr.entities, fr.rows_extracted, fr.status = ["documents"], 1, "loaded"
                if not rec["char_count"]:
                    fr.status, fr.message = "quarantined", "no extractable text"
                    documents.pop()
                    chunks = [c for c in chunks if c["doc_id"] != rec["doc_id"]]
            else:
                fr.role, fr.status, fr.message = "quarantine", "quarantined", f"no handler for {info.detected_format} content"
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the batch
            log.exception("failed on %s", path.name)
            fr.status, fr.message = "quarantined", f"extract_error: {type(exc).__name__}: {str(exc)[:200]}"
            for e in fr.entities:  # drop partial output of this file
                extracted[e] = [d for d in extracted[e] if not (d["source_file"] == path.name).all()]
            fr.entities = []
        if info.mismatch and info.note not in fr.message:
            fr.message = (fr.message + "; " if fr.message else "") + info.note
        if fr.status == "quarantined":
            shutil.copy2(path, data_dir / "quarantine" / path.name)
            quarantine.append({"etl_batch_id": batch, "file": path.name, "sha256": info.sha256, "detected_format": info.detected_format,
                               "condition": info.condition, "reason": fr.message})
        fr.finished = _now()
        log.info("%-45s %-12s %s", path.name, fr.status, fr.message)

    # ---- entity processing
    good, rejected, dups, stats = {}, {}, [], {}
    for ent in ENTITY_ORDER:
        frames = extracted[ent]
        df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=ENTITY_COLUMNS[ent] + ["source_file", "source_ref", "_issues", "_prio", "_order"])
        st = {"extracted": len(df)}
        df = clean.standardise(ent, df, as_of)
        df, dlog, conflicts = clean.deduplicate(ent, df)
        st["duplicates_exact"] = int((dlog["kind"] == "exact").sum())
        st["duplicates_same_key"] = int((dlog["kind"] == "same_key").sum())
        st["conflicting_records"] = len(conflicts)
        dups.append(dlog)
        df, rej = clean.validate(ent, df, as_of)
        pre = [p.assign(**{c: None for c in ENTITY_COLUMNS[ent] if c not in p}) for p in pre_rejected[ent]]
        rejected[ent] = pd.concat([x for x in [*pre, conflicts, rej] if len(x)], ignore_index=True) if (pre or len(conflicts) or len(rej)) else pd.DataFrame(columns=list(df.columns) + ["reject_reason"])
        good[ent] = df
        stats[ent] = st
    before = {e: len(rejected[e]) for e in ENTITY_ORDER}
    clean.reconcile(good, rejected)

    # ---- write outputs
    out_rows = {}
    for ent in ENTITY_ORDER:
        role = SPECS[ent].role
        target = data_dir / ("ml_holdout" if role == "holdout" else "good-data") / f"{ent}.parquet"
        fin = _finalise(good[ent], ent, batch)
        fin.to_parquet(target, index=False)
        r = rejected[ent]
        if len(r):
            r = _str_frame(r.assign(etl_batch_id=batch))
            r.to_parquet(data_dir / "rejected" / f"{ent}.parquet", index=False)
        st = stats[ent]
        st["rejected_validation"] = before[ent]
        st["rejected_reconcile"] = len(rejected[ent]) - before[ent]
        st["good"] = len(fin)
        flags = fin["dq_flags"].dropna().str.split(";").explode()
        st["flags"] = {k: int(v) for k, v in flags.value_counts().items()}
        reasons = r["reject_reason"].str.split(";").explode().str.replace(r"\(kept=.*\)", "", regex=True) if len(r) else pd.Series(dtype=str)
        st["reject_reasons"] = {k: int(v) for k, v in reasons.value_counts().items()}
        st["null_rate"] = {c: round(float(fin[c].isna().mean()), 4) for c in ENTITY_COLUMNS[ent] if fin[c].isna().any()}
        out_rows[ent] = fin
    dup_all = pd.concat([d for d in dups if len(d)], ignore_index=True) if any(len(d) for d in dups) else pd.DataFrame()
    for ent, g in dup_all.groupby("entity") if len(dup_all) else []:
        _str_frame(g.assign(etl_batch_id=batch)).to_parquet(data_dir / "duplicates" / f"{ent}.parquet", index=False)
    docs = pd.DataFrame(documents)
    docs.to_parquet(data_dir / "good-data" / "documents.parquet", index=False)
    pd.DataFrame(chunks).assign(etl_batch_id=batch).to_parquet(data_dir / "good-data" / "document_chunks.parquet", index=False)
    stats["documents"] = {"good": len(docs), "chunks": len(chunks), "by_type": docs["doc_type"].value_counts().to_dict() if len(docs) else {}}
    pd.DataFrame(quarantine, columns=["etl_batch_id", "file", "sha256", "detected_format", "condition", "reason"]).to_csv(
        data_dir / "quarantine" / "quarantine_log.csv", index=False)

    # ---- per-file execution log
    def per_file(frame_map: dict, col="source_file") -> pd.Series:
        parts = [f[col] for f in frame_map.values() if len(f) and col in f]
        return pd.concat(parts).value_counts() if parts else pd.Series(dtype=int)

    good_by_file = per_file(out_rows)
    rej_by_file = per_file(rejected)
    dup_by_file = dup_all["source_file"].value_counts() if len(dup_all) else pd.Series(dtype=int)
    rows = []
    for fr in runs:
        f = fr.info.file
        is_doc = fr.role == "document" and fr.status == "loaded"
        rows.append({
            "etl_batch_id": batch, "file": f, "sha256": fr.info.sha256, "size_bytes": fr.info.size_bytes, "ext_format": fr.info.ext_format,
            "detected_format": fr.info.detected_format, "format_mismatch": fr.info.mismatch, "condition": fr.info.condition,
            "role": fr.role, "handler": fr.handler, "entities": ",".join(sorted(set(fr.entities))), "status": fr.status,
            "rows_extracted": fr.rows_extracted, "rows_good": 1 if is_doc else int(good_by_file.get(f, 0)),
            "rows_rejected": int(rej_by_file.get(f, 0)), "rows_duplicate": int(dup_by_file.get(f, 0)),
            "started_at": fr.started.isoformat(timespec="seconds"), "finished_at": fr.finished.isoformat(timespec="seconds"),
            "duration_ms": int((fr.finished - fr.started).total_seconds() * 1000), "message": fr.message,
        })
    exec_log = pd.DataFrame(rows, columns=LOG_COLUMNS)
    log_path = data_dir / "etl_logs" / "etl_execution_log.csv"
    exec_log.to_csv(log_path, mode="a", header=not log_path.exists(), index=False)

    summary = {
        "etl_batch_id": batch, "status": "completed", "as_of": str(as_of.date()), "raw_dir": str(raw_dir), "files": len(files),
        "files_by_status": exec_log["status"].value_counts().to_dict(),
        "format_mismatches": exec_log.loc[exec_log["format_mismatch"], ["file", "ext_format", "detected_format"]].to_dict("records"),
        "quarantine": quarantine, "entities": stats, "seconds": round(time.time() - t0, 1),
    }
    from .report import write_report

    write_report(summary, exec_log, data_dir / "data_quality_reports")
    registry_path.write_text(json.dumps({"etl_batch_id": batch, "as_of": str(as_of.date()), "files": current}, indent=1), encoding="utf-8")
    return summary

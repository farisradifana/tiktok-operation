"""CLI: python -m src.data_generator [--out raw-data] [--seed N] [--scale F] [--force]

Writes every generated source file into ONE flat folder (default: raw-data/).
A manifest of counts and injected noise goes to data/generator_manifest.json (outside the raw folder).
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

from .config import GeneratorConfig
from .documents import write_all_documents
from .entities import generate_tables
from .noise import NoiseLog
from .structured import write_all_structured

log = logging.getLogger("data_generator")
ROOT = Path(__file__).resolve().parents[2]


def run(out: Path, seed: int, scale: float, force: bool, manifest: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    existing = [p for p in out.iterdir() if p.is_file()]
    if existing and not force:
        raise SystemExit(f"{out} already has {len(existing)} files. Use --force to overwrite generated files.")
    if force:
        for p in existing:
            p.unlink()

    t0 = time.time()
    cfg = GeneratorConfig(seed=seed, scale=scale)
    T = generate_tables(cfg)
    log.info("entities generated in %.1fs", time.time() - t0)
    nl = NoiseLog()
    rng = np.random.default_rng(seed + 1)
    brand = write_all_structured(T, out, rng, nl)
    write_all_documents(T, out, rng, nl, brand)

    files = sorted(p for p in out.iterdir() if p.is_file())
    ext = Counter(p.suffix.lower() for p in files)
    clean = {k: len(getattr(T, k)) for k in ["sellers", "products", "transactions", "violations", "investigations", "enforcement", "appeals", "operational_events"]}
    result = {
        "seed": seed, "scale": scale, "as_of": str(cfg.as_of), "output_dir": str(out),
        "clean_entity_counts": clean, "clean_total": sum(clean.values()),
        "file_count": len(files), "files_by_extension": dict(ext),
        "files": {p.name: p.stat().st_size for p in files},
        "noise": nl.as_dict(), "seconds": round(time.time() - t0, 1),
    }
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=os.getenv("RAW_DATA_DIR", "raw-data"))
    ap.add_argument("--seed", type=int, default=int(os.getenv("GENERATOR_SEED", 20261213)))
    ap.add_argument("--scale", type=float, default=float(os.getenv("GENERATOR_SCALE", 1.0)))
    ap.add_argument("--manifest", default="data/generator_manifest.json")
    ap.add_argument("--force", action="store_true", help="delete existing files in --out first")
    a = ap.parse_args(argv)
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    out = (ROOT / a.out) if not Path(a.out).is_absolute() else Path(a.out)
    man = (ROOT / a.manifest) if not Path(a.manifest).is_absolute() else Path(a.manifest)
    r = run(out, a.seed, a.scale, a.force, man)
    print(f"OK: {r['file_count']} files, {r['clean_total']:,} clean records, {r['seconds']}s -> {out}")
    print("by extension:", r["files_by_extension"])
    return 0


if __name__ == "__main__":
    sys.exit(main())

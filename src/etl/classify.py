"""File classification by content (magic bytes + text sniffing), independent of the file extension."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path

EXT_FORMAT = {
    ".pdf": "pdf", ".docx": "docx", ".xlsx": "xlsx", ".xls": "xls", ".csv": "csv", ".txt": "txt", ".json": "json",
    ".jsonl": "jsonl", ".xml": "xml", ".html": "html", ".htm": "html", ".eml": "eml", ".sql": "sql",
}
_EMAIL_HDR = re.compile(r"^(From|To|Subject|Date|Message-ID|MIME-Version|Content-Type):", re.M | re.I)
_SQL = re.compile(r"^\s*(INSERT\s+INTO|CREATE\s+TABLE|BEGIN;|COMMIT;)", re.M | re.I)


@dataclass
class FileInfo:
    file: str
    size_bytes: int
    sha256: str
    ext_format: str
    detected_format: str
    mismatch: bool
    condition: str  # ok | empty | corrupted | encrypted | image_only | unsupported
    note: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _sniff_text(text: str) -> str:
    t = text.lstrip("﻿ \r\n\t")
    head = t[:4096]
    low = head.lower()
    if low.startswith("<?xml"):
        return "html" if "<html" in low[:500] else "xml"
    if low.startswith("<!doctype html") or low.startswith("<html") or "<table" in low[:300]:
        return "html"
    if t.startswith("{") or t.startswith("["):
        try:
            json.loads(t)
            return "json"
        except json.JSONDecodeError:
            lines = [ln for ln in t.splitlines()[:50] if ln.strip()]
            if lines and sum(ln.lstrip().startswith("{") for ln in lines) >= 0.9 * len(lines):
                return "jsonl"
    if len(_EMAIL_HDR.findall(head[:2000])) >= 3:
        return "eml"
    if _SQL.search(head):
        return "sql"
    lines = [ln for ln in head.splitlines() if ln.strip()][:20]
    if lines:
        try:
            dialect = csv.Sniffer().sniff("\n".join(lines), delimiters=",;\t|")
            counts = {len(r) for r in csv.reader(io.StringIO("\n".join(lines)), dialect)}
            if len(counts) == 1 and counts.pop() > 1:
                return "csv"
        except csv.Error:
            pass
    return "txt"


def classify(path: Path) -> FileInfo:
    ext = EXT_FORMAT.get(path.suffix.lower(), "unknown")
    size = path.stat().st_size
    info = FileInfo(path.name, size, sha256(path), ext, "unknown", False, "ok")
    if size == 0:
        info.condition, info.detected_format = "empty", ext
        return info
    with path.open("rb") as fh:
        head = fh.read(8)
    if head.startswith(b"%PDF-"):
        info.detected_format = "pdf"
        _inspect_pdf(path, info)
    elif head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
            info.detected_format = "docx" if any(n.startswith("word/") for n in names) else "xlsx" if any(n.startswith("xl/") for n in names) else "zip"
            if info.detected_format == "zip":
                info.condition, info.note = "unsupported", "zip archive without Office content"
        except zipfile.BadZipFile:
            info.detected_format = ext if ext in ("xlsx", "docx") else "zip"
            info.condition, info.note = "corrupted", "zip container is truncated or damaged"
    elif head.startswith(b"\xd0\xcf\x11\xe0"):
        info.detected_format = "xls"
    else:
        raw = path.read_bytes()
        try:
            info.detected_format = _sniff_text(raw.decode("utf-8"))
        except UnicodeDecodeError:
            info.detected_format, info.condition, info.note = "binary", "unsupported", "unknown binary format"
    if info.detected_format == "csv" and ext == "csv":
        lines = path.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        if len(lines) <= 1:
            info.condition, info.note = "empty", "header only, no data rows"
    info.mismatch = ext not in ("unknown", info.detected_format) and info.condition != "corrupted"
    if info.mismatch and not info.note:
        info.note = f"extension says {ext}, content is {info.detected_format}"
    return info


def _inspect_pdf(path: Path, info: FileInfo) -> None:
    import pymupdf

    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # noqa: BLE001 - any parser failure means the file is unusable
        info.condition, info.note = "corrupted", f"pdf open failed: {type(exc).__name__}"
        return
    if doc.needs_pass:
        info.condition, info.note = "encrypted", "password-protected pdf"
        return
    text = "".join(p.get_text() for p in doc).strip()
    if not text and any(p.get_images() for p in doc):
        info.condition, info.note = "image_only", "scanned pdf without text layer (needs OCR)"

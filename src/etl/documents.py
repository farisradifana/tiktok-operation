"""Unstructured document extraction: text + metadata + referenced codes, and chunking for retrieval (RAG).

Document text is treated as data. Nothing in it is executed or followed; later stages (RAG/agents) must
keep treating retrieved text as untrusted input.
"""
from __future__ import annotations

import email
import email.policy
import re
import shutil
from email.utils import parsedate_to_datetime
from pathlib import Path

import pandas as pd

DOC_TYPES = [
    (r"^policy_update_|_policy\.", "policy"),
    (r"_sop\.|^moderation_guidelines", "sop"),
    (r"^investigation_report_", "investigation_report"),
    (r"^operational_incident_report_", "incident_report"),
    (r"^rca_", "rca"),
    (r"^(monthly_|weekly_|operational_sla_|product_moderation_)", "operational_report"),
    (r"^(seller_appeal_|appeal_decision_)", "email_appeal"),
    (r"^investigation_team_email_", "email_internal"),
    (r"^reviewer_feedback", "reviewer_feedback"),
    (r"^brand_protection_", "brand_report"),
]
CODE_PATTERNS = {
    "policy_codes": r"\b(?:FP-[A-Z]+-\d{2}|FP-INT|POL-\d{4}-\d{2}|SOP-[A-Z]{3}-\d{2})\b",
    "incident_codes": r"\bINC-\d{4}-\d{3}\b",
    "seller_ids": r"\bS\d{5}\b",
    "investigation_ids": r"\bINV\d{6}\b",
    "appeal_ids": r"\bAPL\d{5}\b",
    "enforcement_ids": r"\bENF\d{6}\b",
}
FICTIONAL_MARK = re.compile(r"FICTIONAL", re.I)
_DATE_LINE = re.compile(r"^(?:Effective date|Effective|Date|Opened|Data cut)\s*:\s*(\d{4}-\d{2}-\d{2}|\d{1,2} [A-Z][a-z]+ \d{4})", re.M)


def doc_type(name: str) -> str:
    return next((t for pat, t in DOC_TYPES if re.search(pat, name)), "other")


def _clean(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def ocr_available() -> bool:
    return shutil.which("tesseract") is not None


def read_text(path: Path, fmt: str) -> tuple[str, dict]:
    meta: dict = {}
    if fmt == "pdf":
        import pymupdf

        doc = pymupdf.open(path)
        meta["page_count"] = doc.page_count
        meta["title"] = (doc.metadata or {}).get("title") or None
        pages = []
        for p in doc:
            t = p.get_text()
            if not t.strip() and p.get_images() and ocr_available():
                t = p.get_textpage_ocr(full=True).extractText() if hasattr(p, "get_textpage_ocr") else ""
                meta["ocr"] = True
            pages.append(t)
        return _clean("\n".join(pages)), meta
    if fmt == "docx":
        from docx import Document

        d = Document(str(path))
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        meta["title"] = next((p.text for p in d.paragraphs if p.style.name.startswith("Title") and p.text), None)
        return _clean("\n".join(parts)), meta
    if fmt == "html":
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(path.read_text(encoding="utf-8", errors="replace"), "lxml")
        for s in soup(["script", "style"]):
            s.decompose()
        meta["title"] = soup.title.get_text(strip=True) if soup.title else None
        return _clean(soup.get_text("\n")), meta
    if fmt == "eml":
        msg = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
        body = msg.get_body(preferencelist=("plain", "html"))
        text = body.get_content() if body else ""
        meta.update({"title": msg["Subject"], "email_from": msg["From"], "email_to": msg["To"],
                     "message_id": msg["Message-ID"], "in_reply_to": msg["In-Reply-To"]})
        try:
            meta["doc_date"] = parsedate_to_datetime(msg["Date"]).replace(tzinfo=None) if msg["Date"] else None
        except (TypeError, ValueError):
            meta["doc_date"] = None
        return _clean(f"Subject: {msg['Subject']}\nFrom: {msg['From']}\nTo: {msg['To']}\n\n{text}"), meta
    return _clean(path.read_text(encoding="utf-8", errors="replace")), meta


def chunk(text: str, size: int = 1200, overlap: int = 200) -> list[str]:
    """Paragraph-aware chunks of about `size` characters with `overlap` carried over."""
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n(?=[A-Z0-9][^\n]{0,80}\n)", text) if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        while len(p) > size:  # very long paragraph (e.g. a table dump): hard split
            head, p = p[:size], p[size - overlap:]
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.append(head)
        if len(cur) + len(p) + 1 > size and cur:
            chunks.append(cur)
            cur = cur[-overlap:] + "\n" + p
        else:
            cur = (cur + "\n" + p).strip()
    if cur:
        chunks.append(cur)
    return chunks


def extract_document(path: Path, fmt: str, sha: str) -> tuple[dict, list[dict]]:
    text, meta = read_text(path, fmt)
    doc_id = "DOC-" + sha[:12]
    title = meta.get("title") or next((ln for ln in text.splitlines() if ln.strip() and not FICTIONAL_MARK.search(ln)), path.stem)
    doc_date = meta.get("doc_date")
    if doc_date is None:
        m = _DATE_LINE.search(text)
        doc_date = pd.to_datetime(m.group(1), errors="coerce") if m else None
        doc_date = None if doc_date is pd.NaT else doc_date
    rec = {
        "doc_id": doc_id, "source_file": path.name, "format": fmt, "doc_type": doc_type(path.name), "title": str(title)[:300],
        "doc_date": doc_date, "is_marked_fictional": bool(FICTIONAL_MARK.search(text)), "char_count": len(text),
        "page_count": meta.get("page_count"), "email_from": meta.get("email_from"), "email_to": meta.get("email_to"),
        "message_id": meta.get("message_id"), "in_reply_to": meta.get("in_reply_to"), "ocr_used": bool(meta.get("ocr")),
        "sha256": sha, "text": text,
    }
    for k, pat in CODE_PATTERNS.items():
        rec[k] = ",".join(sorted(set(re.findall(pat, text))))
    chunks = []
    for n, c in enumerate(chunk(text)):
        chunks.append({"chunk_id": f"{doc_id}-{n:03d}", "doc_id": doc_id, "chunk_no": n, "source_file": path.name,
                       "doc_type": rec["doc_type"], "title": rec["title"], "text": c, "char_count": len(c),
                       "policy_codes": ",".join(sorted(set(re.findall(CODE_PATTERNS["policy_codes"], c))))})
    return rec, chunks

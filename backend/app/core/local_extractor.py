"""Local extractor: DocumentProcessor + Extraction layer (TATR + TrOCR) + Structuring layer.

Input: a PDF (any number of pages, up to document.MAX_PAGES) or an image.
Every table on every page is extracted. Each one becomes either:
  - invoice  (QTY | UNIT PRICE | AMOUNT columns): checked by reasoner.py
  - generic  (any other financial table): checked by table_reasoner.py

Digital PDFs are read from their own text layer (exact); scanned pages and
images are OCR'd. Runs fully on the local GPU; no API key.
"""

from __future__ import annotations

import base64
import io
import threading

from PIL import Image

from app.core import document, structurer, tatr_extractor

PROVIDER = "local (Table Transformer + TrOCR)"
PREVIEW_WIDTH = 1100

# One request on the GPU at a time: a second concurrent request would only
# compete for the same 8 GB of memory (design review: cap GPU concurrency).
_GPU_LOCK = threading.Lock()


def warm_up() -> None:
    """Load the models now instead of on the first request (~10 s)."""
    tatr_extractor._models()


def _structure(raw: dict, page: document.Page, lines: list[list[dict]]) -> dict:
    if structurer.is_invoice_table(raw):
        out = structurer.structure_invoice(raw, lines)
        out["kind"] = "invoice"
        out["_raw"] = {"cells": raw["cells"], "totals_lines": [[s["text"] for s in l] for l in lines]}
    else:
        out = {"kind": "generic", "cells": raw["cells"], "confidence": raw["confidence"]}
    out["_provider"] = PROVIDER
    out["source"] = raw["source"]
    out["bbox"] = raw["bbox"]
    return out


def _is_real_table(raw: dict) -> bool:
    """Drop detections with no financial content (a paragraph or a logo seen as a table)."""
    numeric = sum(any(ch.isdigit() for ch in cell) for row in raw["cells"] for cell in row)
    return len(raw["cells"]) >= 2 and numeric >= 2


def _preview(image: Image.Image) -> str:
    """A page image as a small JPEG data URL, for showing the page next to its tables."""
    if image.width > PREVIEW_WIDTH:
        image = image.resize((PREVIEW_WIDTH, round(image.height * PREVIEW_WIDTH / image.width)))
    buf = io.BytesIO()
    image.save(buf, "JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def extract_document(data: bytes, mime_type: str = "") -> dict:
    """PDF or image bytes -> {"items": [{"page", "table"}], "pages_total", "pages_read", "page_images"}.

    Raises ValueError when nothing usable is found.
    """
    pages, total = document.load(data, mime_type)
    pdf = document.is_pdf(data, mime_type)
    items, previews = [], {}
    with _GPU_LOCK:
        for page in pages:
            text_fn = page.text_in if page.has_text else None
            found = [t for t in tatr_extractor.extract_tables(page.image, text_fn) if _is_real_table(t)]
            for raw in found:
                invoice = structurer.is_invoice_table(raw)
                lines = tatr_extractor.extract_lines_below(page.image, raw["bbox"], text_fn=text_fn) if invoice else []
                items.append({"page": page.number, "table": _structure(raw, page, lines)})
            if found and pdf:
                previews[page.number] = _preview(page.image)
    if not items:
        where = f"any of the {len(pages)} page(s) read" if pdf else "the image"
        raise ValueError(f"No table was found in {where}.")
    return {"items": items, "pages_total": total, "pages_read": len(pages), "page_images": previews}


def extract(image_bytes: bytes, mime_type: str = "image/png") -> dict:
    """Single-table API (kept for scripts): the largest table of the document."""
    doc = extract_document(image_bytes, mime_type)

    def size(it):
        t = it["table"]
        return len(t.get("cells") or t.get("line_items") or [])
    return max(doc["items"], key=size)["table"]

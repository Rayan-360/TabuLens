"""TabuLens demo API.

POST /extract   — upload a PDF or an image -> extract every table -> validate each.
POST /validate  — re-check a table a person corrected (human review); no GPU.
/extract returns {
  "items": [{"page", "table", "validation", "review", "analytics"}, ...],   # one per table found
  "pages_total", "pages_read", "page_images": {page: data URL},
  "table", "validation",                             # the first item (older clients)
}

Extractor is chosen by the EXTRACTOR env var:
  local (default) — Table Transformer + TrOCR on the local GPU, no API key; PDFs and images
  groq            — Groq vision model (needs GROQ_API_KEY); images only
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware

from app.core import analytics, document, reasoner, review, table_reasoner

load_dotenv()  # reads backend/.env

EXTRACTOR = os.environ.get("EXTRACTOR", "local").lower()
MAX_UPLOAD_MB = 25

if EXTRACTOR == "groq":
    from app.core import extractor as _groq
else:
    from app.core import local_extractor as _local


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if EXTRACTOR != "groq":
        await run_in_threadpool(_local.warm_up)   # load models before the first request
    yield


app = FastAPI(title="TabuLens", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_methods=["*"],
    allow_headers=["*"],
)


def _validate(table: dict) -> dict:
    # Invoices use the fixed invoice rules; any other table uses the generic reasoner.
    if table.get("kind") == "generic":
        return table_reasoner.validate(table)
    return reasoner.validate(table)


def _assess(table: dict) -> dict:
    """Everything computed from a table: checks, review status, anomalies and insights.

    Used for a fresh extraction AND after a correction, so none of it can go stale.
    """
    validation = _validate(table)
    rev = review.assess(table, validation)
    return {"validation": validation, "review": rev, "analytics": analytics.analyse_table(table, rev)}


def _run(data: bytes, mime: str) -> dict:
    if EXTRACTOR == "groq":
        if document.is_pdf(data, mime):
            raise ValueError("PDFs need the local extractor (EXTRACTOR=local).")
        doc = {"items": [{"page": 1, "table": _groq.extract(data, mime)}],
               "pages_total": 1, "pages_read": 1, "page_images": {}}
    else:
        doc = _local.extract_document(data, mime)
    for item in doc["items"]:
        item.update(_assess(item["table"]))
    doc["table"], doc["validation"] = doc["items"][0]["table"], doc["items"][0]["validation"]
    return doc


MAX_ROWS, MAX_COLS = 1000, 60


def _check_table_shape(table: dict) -> None:
    """Reject malformed or oversized tables sent back by a client before re-checking them."""
    if not isinstance(table, dict):
        raise HTTPException(422, "table must be an object")
    if table.get("kind") == "generic":
        cells, conf = table.get("cells"), table.get("confidence")
        ok = (isinstance(cells, list) and len(cells) <= MAX_ROWS
              and all(isinstance(r, list) and len(r) <= MAX_COLS and all(isinstance(c, str) for c in r) for r in cells)
              and (conf is None or (isinstance(conf, list) and len(conf) == len(cells))))
    else:
        items = table.get("line_items")
        ok = (isinstance(items, list) and len(items) <= MAX_ROWS
              and all(isinstance(i, dict) and all(isinstance(i.get(k), (int, float)) for k in ("qty", "unit_price", "line_total"))
                      for i in items)
              and all(table.get(k) is None or isinstance(table.get(k), (int, float)) for k in ("subtotal", "tax", "grand_total")))
    if not ok:
        raise HTTPException(422, "table is malformed or too large")


@app.get("/health")
def health():
    return {"status": "ok", "extractor": EXTRACTOR}


@app.post("/validate")
def revalidate(body: dict = Body(...)):
    """Re-check a table after a person corrected some cells (human review).

    No extraction and no GPU: just the reasoner, so it answers instantly.
    """
    table = body.get("table")
    _check_table_shape(table)
    return _assess(table)


@app.post("/extract")
async def extract(file: UploadFile = File(...)):
    data = await file.read()
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"File is larger than {MAX_UPLOAD_MB} MB.")
    try:
        # Model inference is blocking; keep it off the event loop.
        return await run_in_threadpool(_run, data, file.content_type or "")
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:
        raise HTTPException(502, f"Extraction failed: {e}")

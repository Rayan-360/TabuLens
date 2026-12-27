"""TabuLens API.

POST   /extract                   upload a PDF or image -> read, check and SAVE every table
GET    /documents                 saved documents, newest first, with the tables waiting for review
GET    /documents/{id}            one saved document (same shape as /extract)
GET    /documents/{id}/file       the original upload, as a download
DELETE /documents/{id}            permanently delete it, its tables and its corrections
POST   /tables/{id}/corrections   {"version", "key", "value"}: correct one cell and re-check
PUT    /tables/{id}/reviewed      {"version", "reviewed"}: sign off, or undo it
GET    /documents/{id}/overview    key figures, facts and warnings together; ?compare_with={id} (see overview.py)
POST   /ask                       {"question", "document_id"?, "previous"?}: find saved numbers that answer it (see ask.py)

A document is {"id", "name", "created_at", "pages_total", "pages_read", "page_images", "items"};
an item is    {"id", "version", "page", "table", "validation", "review", "analytics",
               "suggestions", "corrections", "reviewed", "reviewed_at"}.
An out-of-date "version" gets 409: the table changed since the client loaded it.

Extractor is chosen by the EXTRACTOR env var:
  local (default) — Table Transformer + TrOCR on the local GPU, no API key; PDFs and images
  groq            — Groq vision model (needs GROQ_API_KEY); images only

There are no logins: this is a single-user app for one computer. Requests from other
websites (Origin) or through another host name (DNS rebinding) are refused, because
saved documents would otherwise be reachable from any page open in the browser.

End-to-end check:  python scripts/check_api.py
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from functools import partial
from pathlib import PurePath
from urllib.parse import quote

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.core import analytics, ask, corrections, document, overview, reasoner, review, store, suggest, table_reasoner

load_dotenv()  # reads backend/.env

EXTRACTOR = os.environ.get("EXTRACTOR", "local").lower()
MAX_UPLOAD_MB = 25
ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]
log = logging.getLogger("tabulens")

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


@app.middleware("http")
async def refuse_other_sites(request: Request, call_next):
    # CORS only hides responses from other sites; it does not stop their uploads.
    origin = request.headers.get("origin")
    if origin is not None and origin not in ORIGINS:
        return JSONResponse({"detail": "Requests from other websites are not allowed."}, 403)
    return await call_next(request)


app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["*"], allow_headers=["*"])
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])


@app.exception_handler(store.NotFound)
def _not_found(_request: Request, e: store.NotFound):
    return JSONResponse({"detail": str(e)}, 404)


@app.exception_handler(store.Conflict)
def _conflict(_request: Request, e: store.Conflict):
    return JSONResponse({"detail": str(e)}, 409)


# ---------------------------------------------------------------- reading and checking

def _assess(table: dict) -> dict:
    """Everything computed from a table: checks, review status, anomalies, insights and suggested corrections.

    Used for a fresh extraction AND after a correction, so none of it can go stale.
    """
    # Invoices use the fixed invoice rules; any other table uses the generic reasoner.
    check = table_reasoner.validate if table.get("kind") == "generic" else reasoner.validate
    validation = check(table)
    rev = review.assess(table, validation)
    return {"validation": validation, "review": rev, "analytics": analytics.analyse_table(table, rev),
            "suggestions": suggest.suggest(table, validation)}


def _read(data: bytes, mime: str) -> dict:
    if EXTRACTOR == "groq":
        if document.is_pdf(data, mime):
            raise ValueError("PDFs need the local extractor (EXTRACTOR=local).")
        pages, _ = document.load(data, mime)
        doc = {"items": [{"page": 1, "table": _groq.extract(data, mime)}],
               "pages_total": 1, "pages_read": 1, "page_images": {1: document.preview(pages[0].image)}}
    else:
        ask.unload()                              # 8 GB is tight for OCR and the AI model together
        doc = _local.extract_document(data, mime)
    for item in doc["items"]:
        item.update(_assess(item["table"]))
    return doc


@app.get("/health")
def health():
    return {"status": "ok", "extractor": EXTRACTOR}


@app.post("/extract")
async def extract(file: UploadFile = File(...)):
    data = await file.read()
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"File is larger than {MAX_UPLOAD_MB} MB.")
    try:
        # Model inference is blocking; keep it off the event loop.
        doc = await run_in_threadpool(_read, data, file.content_type or "")
    except ValueError as e:
        raise HTTPException(422, str(e))
    except Exception as e:
        log.exception("extraction failed")
        raise HTTPException(502, f"Extraction failed: {e}")

    # Keep only the file name (some clients send a whole path), without control characters.
    name = PurePath((file.filename or "").replace("\\", "/")).name
    name = "".join(ch for ch in name if ch.isprintable())[:200] or "document"
    try:
        document_id = await run_in_threadpool(store.save_document, name, data, doc)
        return await run_in_threadpool(store.get_document, document_id)
    except Exception:
        log.exception("saving failed")
        raise HTTPException(500, "The document was read, but it could not be saved. Check the disk space and try again.")


# ---------------------------------------------------------------- saved documents

@app.get("/documents")
def list_documents():
    return store.list_documents()


@app.get("/documents/{document_id}")
def get_document(document_id: str):
    return store.get_document(document_id)


@app.get("/documents/{document_id}/overview")
def get_overview(document_id: str, compare_with: str | None = None):
    """Key figures, facts and warnings for the whole document, worked out from its saved tables now."""
    return overview.build(store.all_tables(document_id), store.all_tables(compare_with) if compare_with else None)


@app.get("/documents/{document_id}/file")
def get_file(document_id: str):
    name, data = store.get_file(document_id)
    # Always a download, never shown in the browser: an uploaded file is untrusted.
    return Response(data, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}",
        "X-Content-Type-Options": "nosniff"})


@app.delete("/documents/{document_id}", status_code=204)
def delete_document(document_id: str):
    store.delete_document(document_id)


# ---------------------------------------------------------------- human review

class CorrectionIn(BaseModel):
    version: int
    key: str = Field(max_length=60)
    value: str = Field(max_length=100)


class ReviewedIn(BaseModel):
    version: int
    reviewed: bool


@app.post("/tables/{table_id}/corrections")
def correct(table_id: str, body: CorrectionIn):
    """Correct one cell of the SAVED table and re-check it. No GPU, so it is instant."""
    try:
        return store.correct(table_id, body.version,
                             partial(corrections.apply, key=body.key, value=body.value), _assess)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.put("/tables/{table_id}/reviewed")
def set_reviewed(table_id: str, body: ReviewedIn):
    return store.set_reviewed(table_id, body.version, body.reviewed)


# ---------------------------------------------------------------- questions

class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    document_id: str | None = Field(default=None, max_length=64)
    previous: str = Field(default="", max_length=500)          # so "and in 2024?" can be understood


@app.post("/ask")
def ask_question(body: AskIn):
    """The local model only chooses rows; every number is copied from the saved tables."""
    return ask.answer(body.question, partial(store.all_tables, body.document_id), previous=body.previous)

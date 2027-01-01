"""End-to-end check of the API with the real models and a TEMPORARY database.

Your saved documents are never touched. Needs httpx (pip install httpx).

    cd backend
    python scripts/check_api.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from functools import partial
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
IMGS = BACKEND.parent / "imgs"
sys.path.insert(0, str(BACKEND))


def main() -> None:
    from fastapi.testclient import TestClient

    import app.main as api

    c = TestClient(api.app, base_url="http://localhost")      # no startup: models load on first use

    def upload(path: Path, name: str, mime: str, **kw):
        return c.post("/extract", files={"file": (name, path.read_bytes(), mime)}, **kw)

    def code(r, expected: int):
        assert r.status_code == expected, (r.status_code, r.text[:300])
        return r

    # Upload -> saved, with a safe name and a page preview even for an image.
    source = IMGS / "balance_sheet_error.png"
    doc = code(upload(source, "C:\\some folder\\bal\u00e9 <b>.png", "image/png"), 200).json()
    assert doc["name"] == "bal\u00e9 <b>.png" and doc["page_images"]["1"].startswith("data:image/jpeg")
    assert c.get(f"/documents/{doc['id']}").json() == doc
    item = doc["items"][0]
    assert item["review"]["state"] == "needs_review" and item["version"] == 1
    assert [w["index"] for w in c.get("/documents").json()[0]["waiting"]] == [0]

    # Correct -> re-checked and saved. Bad input and old versions change nothing.
    row = next(i for i, r in enumerate(item["table"]["cells"]) if r[0].upper().startswith("INVENTOR"))
    url = f"/tables/{item['id']}"
    # The failed check comes with a suggestion, which is saved but not applied.
    assert [(x["key"], x["from"], x["to"]) for x in item["suggestions"] if x["likely"]] == [(f"{row}:1", "1,680", "1,860")], item["suggestions"]

    def correct(version=1, key=f"{row}:1", value="1,860"):
        return c.post(f"{url}/corrections", json={"version": version, "key": key, "value": value})

    for bad in ({"value": "abc"}, {"value": ""}, {"key": "0:0"}, {"key": "x" * 99}, {"value": "1" * 200}):
        code(correct(**bad), 422)
    assert c.get(f"/documents/{doc['id']}").json() == doc
    fixed = code(correct(), 200).json()
    assert fixed["validation"]["status"] == "ok" and fixed["version"] == 2 and not fixed["reviewed"] and fixed["suggestions"] == []
    assert [(x["from"], x["to"]) for x in fixed["corrections"]] == [("1,680", "1,860")]
    assert len(c.get("/documents").json()[0]["waiting"]) == 1                   # passes, but not signed off
    s = c.get("/documents").json()[0]["summaries"]
    assert len(s) == 1 and (s[0]["failed"], s[0]["corrections"], s[0]["reviewed"], s[0]["checks_run"]) == (0, 1, False, True), s
    box = fixed["table"]["bbox_norm"]
    assert 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1, box
    code(correct(), 409)
    code(c.put(f"{url}/reviewed", json={"version": 1, "reviewed": True}), 409)

    # Sign off -> leaves the review list and survives a reload; a new edit withdraws it.
    signed = code(c.put(f"{url}/reviewed", json={"version": 2, "reviewed": True}), 200).json()
    assert signed["reviewed"] and signed["reviewed_at"]
    assert c.get("/documents").json()[0]["summaries"][0]["reviewed"] is True
    assert c.get("/documents").json()[0]["waiting"] == []
    assert c.get(f"/documents/{doc['id']}").json()["items"][0] == signed
    undone = code(correct(version=3, value="1,680"), 200).json()
    assert not undone["reviewed"] and undone["corrections"] == [] and undone["table"] == item["table"]
    assert undone["validation"] == item["validation"]

    # The original file comes back unchanged, always as a download.
    f = code(c.get(f"/documents/{doc['id']}/file"), 200)
    assert f.content == source.read_bytes()
    assert f.headers["content-disposition"].startswith("attachment;") and f.headers["x-content-type-options"] == "nosniff"
    assert "<" not in f.headers["content-disposition"]

    # Other websites, and other host names pointing here, are refused.
    for origin in ("https://evil.example", "null", "http://localhost:3000.evil.example"):
        h = {"Origin": origin}
        code(c.get("/documents", headers=h), 403)
        code(upload(source, "a.png", "image/png", headers=h), 403)
        code(c.delete(f"/documents/{doc['id']}", headers=h), 403)
    code(c.get("/documents", headers={"Host": "evil.example"}), 400)
    for origin in api.ORIGINS:
        r = code(c.options(f"/documents/{doc['id']}", headers={"Origin": origin, "Access-Control-Request-Method": "DELETE"}), 200)
        assert r.headers["access-control-allow-origin"] == origin

    # A digital PDF and an invoice: several tables, and the other correction path.
    pdf = code(upload(IMGS / "annual_report_extract.pdf", "report.pdf", "application/pdf"), 200).json()
    assert [i["page"] for i in pdf["items"]] == [2, 3] and set(pdf["page_images"]) == {"2", "3"}
    inv = code(upload(IMGS / "invoice_error.png", "invoice.png", "image/png"), 200).json()["items"][0]
    r = code(c.post(f"/tables/{inv['id']}/corrections", json={"version": 1, "key": "line:2:unit_price", "value": "75"}), 200).json()
    named = code(c.post(f"/tables/{inv['id']}/corrections", json={"version": 2, "key": "line:2:description", "value": "Monitor arm"}), 200).json()
    assert named["table"]["line_items"][2]["description"] == "Monitor arm" and named["validation"]["status"] == "ok"
    assert r["validation"]["status"] == "ok" and r["corrections"][0]["to"] == "75", r["corrections"]

    # A scan with a typed footer has a few typed words, but its table must still be read from the picture.
    from reportlab.pdfgen import canvas

    from app.core import local_extractor
    scan = Path(os.environ["TABULENS_DB"]).with_name("scan.pdf")
    paper = canvas.Canvas(str(scan), pagesize=(612, 792))
    paper.drawImage(str(source), 46, 170, 520, 615)
    paper.drawString(150, 30, "Scanned by OfficeScan on 12 May 2025, page 1")
    paper.save()
    load, locked = local_extractor.document.load, []
    local_extractor.document.load = lambda *a: (locked.append(local_extractor._GPU_LOCK.locked()), load(*a))[1]
    try:
        read = code(upload(scan, "scan.pdf", "application/pdf"), 200).json()
    finally:
        local_extractor.document.load = load
    assert read["items"][0]["table"]["source"] == "ocr" and len(read["items"][0]["table"]["cells"]) > 15
    assert locked == [True]                                                     # two PDFs opened at once crash PDFium
    code(c.delete(f"/documents/{read['id']}"), 204)

    # An invoice without a subtotal, whose total is wrong because of a discount and a fee: found, then corrected.
    paper = canvas.Canvas(str(scan), pagesize=(612, 792))
    rows = [("Description", "Qty", "Unit Price", "Amount"), ("Office desk", "2", "150.00", "300.00"), ("Taxi fare", "1", "40.00", "40.00"),
            ("LED panel", "4", "15.00", "60.00"), ("Setup", "", "", "25.00")]
    for y, row in zip(range(690, 0, -24), rows):
        paper.drawString(55, y, row[0])
        for x, text in zip((330, 430, 555), row[1:]):
            paper.drawRightString(x, y, text)
        paper.line(50, y - 7, 560, y - 7)
    for y, name, text in ((560, "Discount", "20.00"), (538, "CGST 9%", "36.45"), (516, "SGST 9%", "36.45"), (494, "Grand Total", "487.90")):
        paper.drawString(360, y, name)
        paper.drawRightString(555, y, text)
    paper.save()
    bill = code(upload(scan, "bill.pdf", "application/pdf"), 200).json()
    it = bill["items"][0]
    assert [i["location"] for i in it["validation"]["issues"]] == ["grand_total"], it["validation"]
    assert [x["label"] for x in it["table"]["extras"]] == ["Discount", "SGST 9%"] and it["table"]["line_items"][3]["qty"] is None
    fixed = code(c.post(f"/tables/{it['id']}/corrections", json={"version": it["version"], "key": "extra:0:amount", "value": "10"}), 200).json()
    assert fixed["validation"]["status"] == "ok" and fixed["corrections"][0]["where"] == "Discount", fixed["validation"]
    code(c.delete(f"/documents/{bill['id']}"), 204)

    # Questions: the model is replaced here, so this checks everything around it.
    real = api.ask.answer
    api.ask.answer = partial(real, choose=lambda q, options: [0], confirm=lambda q, row: True, sort=lambda q: "one_number")
    try:
        r = code(c.post("/ask", json={"question": "unit price of the monitor arm in the invoice"}), 200).json()
        assert r["state"] == "answered" and r["answers"][0]["document"] == "invoice.png", r
        r = code(c.post("/ask", json={"question": "What was revenue in 2025?", "document_id": pdf["id"]}), 200).json()
        assert [(a["value"], a["column"], a["table_index"]) for a in r["answers"]] == [("12,400", "FY2025", 1)], r
        r = code(c.post("/ask", json={"question": "How much did revenue grow in 2025?", "document_id": pdf["id"]}), 200).json()
        assert r["calculation"]["value"] == "+13.8%" and len(r["answers"]) == 2, r
        assert code(c.post("/ask", json={"question": "revenue in 1999"}), 200).json()["state"] == "not_found"
        code(c.post("/ask", json={"question": "revenue", "document_id": "missing"}), 404)
        for bad in ({"question": ""}, {"question": "x" * 501}, {}):
            code(c.post("/ask", json=bad), 422)
        code(c.post("/ask", json={"question": "revenue"}, headers={"Origin": "https://evil.example"}), 403)
    finally:
        api.ask.answer = real

    x = code(c.get(f"/documents/{doc['id']}/excel"), 200)
    assert x.content[:2] == b"PK" and x.headers["content-disposition"] == "attachment; filename*=UTF-8''bal%C3%A9%20%3Cb%3E.xlsx", x.headers
    code(c.get("/documents/missing/excel"), 404)
    o = code(c.get(f"/documents/{pdf['id']}/overview"), 200).json()
    assert o["figures"][0]["change"]["value"] == "+13.8%" and o["comparison"] is None, o["figures"][:1]
    assert code(c.get(f"/documents/{pdf['id']}/overview?compare_with={doc['id']}"), 200).json()["comparison"] is not None
    code(c.get("/documents/missing/overview"), 404)
    code(c.get(f"/documents/{pdf['id']}/overview?compare_with=missing"), 404)

    # Another person sees none of it, on any address, and cannot change it.
    assert all(any(d.call is api.current_user for d in r.dependant.dependencies) for r in api.app.routes
               if getattr(r, "dependant", None) and r.path != "/health"), "an address does not check who is asking"
    mine = c.get(f"/documents/{pdf['id']}").json()
    api.app.dependency_overrides[api.current_user] = lambda: "someone else"
    try:
        assert c.get("/documents").json() == []
        for part in ("", "/file", "/excel", "/overview"):
            code(c.get(f"/documents/{pdf['id']}{part}"), 404)
        code(c.delete(f"/documents/{pdf['id']}"), 404)
        code(c.post(f"/tables/{mine['items'][0]['id']}/corrections", json={"version": 1, "key": "1:1", "value": "1"}), 404)
        code(c.put(f"/tables/{mine['items'][0]['id']}/reviewed", json={"version": 1, "reviewed": True}), 404)
        code(c.post("/ask", json={"question": "revenue in 2025", "document_id": pdf["id"]}), 404)
        r = code(c.post("/ask", json={"question": "What was revenue in 2025?"}), 200).json()
        assert not r.get("answers") and "12,400" not in str(r), r
        theirs = code(upload(source, "theirs.png", "image/png"), 200).json()
        assert [d["name"] for d in c.get("/documents").json()] == ["theirs.png"]
        code(c.get(f"/documents/{theirs['id']}/overview?compare_with={pdf['id']}"), 404)
    finally:
        api.app.dependency_overrides.clear()
    os.environ["SUPABASE_URL"] = "https://example.test"                         # with sign-in on, no token means no entry
    try:
        for r in (c.get("/documents"), c.get(f"/documents/{pdf['id']}"), c.post("/ask", json={"question": "revenue"}),
                  c.get("/documents", headers={"Authorization": "Bearer nonsense"})):
            code(r, 401)
        code(c.get("/health"), 200)
    finally:
        os.environ["SUPABASE_URL"] = ""
    assert c.get(f"/documents/{pdf['id']}").json() == mine
    code(c.get(f"/documents/{theirs['id']}"), 404)

    # A file that cannot be read is not saved.
    code(c.post("/extract", files={"file": ("a.txt", b"hello", "text/plain")}), 422)
    assert [d["name"] for d in c.get("/documents").json()] == ["invoice.png", "report.pdf", "bal\u00e9 <b>.png"]

    # Deleting removes everything.
    code(c.delete(f"/documents/{doc['id']}"), 204)
    for r in (c.get(f"/documents/{doc['id']}"), c.get(f"/documents/{doc['id']}/file"),
              c.delete(f"/documents/{doc['id']}"), correct(version=4)):
        code(r, 404)
    print("API check passed: save, reopen, correct, sign off, conflicts, downloads, other sites and other people refused, questions, overview, delete")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["TABULENS_DB"] = str(Path(tmp) / "check.db")
        os.environ["SUPABASE_URL"] = ""                      # no sign-in, whatever backend/.env says
        main()

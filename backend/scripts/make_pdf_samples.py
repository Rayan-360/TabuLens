"""Make sample PDFs for testing PDF support.

  annual_report_extract.pdf  - DIGITAL, 3 pages: a text page, a balance sheet with a
                               planted error, an income statement with a planted error.
                               Has a text layer -> read without OCR.
  scanned_balance_sheet.pdf  - SCANNED: the balance-sheet PNG embedded as a picture,
                               no text layer -> OCR fallback.

    cd backend
    python scripts/make_pdf_samples.py
writes to ../imgs/ and ../frontend/public/samples/.
"""

from __future__ import annotations

import copy
import shutil
import sys
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.table_reasoner import _BALANCE_SHEET, _INCOME  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT_DIRS = [ROOT / "imgs", ROOT / "frontend" / "public" / "samples"]
NAVY = (0.12, 0.22, 0.37)
TOTAL_WORDS = ("total", "gross profit", "operating profit", "net profit")


def _table(c: canvas.Canvas, title: str, rows: list[list[str]], top: float) -> None:
    W, _ = A4
    left, right = 22 * mm, W - 22 * mm
    cols = [right - 38 * mm, right]
    c.setFont("Helvetica-Bold", 13)
    c.setFillColorRGB(*NAVY)
    c.drawString(left, top, title)
    c.setFont("Helvetica", 9)
    c.setFillColorRGB(0.4, 0.42, 0.46)
    c.drawString(left, top - 14, "(USD thousands)")
    y = top - 40
    c.setStrokeColorRGB(*NAVY)
    c.setLineWidth(1.2)
    c.line(left, y + 14, right, y + 14)
    for i, row in enumerate(rows):
        label, vals = row[0], row[1:]
        header = i == 0
        section = not header and all(not v for v in vals)
        total = any(w in label.lower() for w in TOTAL_WORDS)
        bold = header or section or total
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 9.5)
        c.setFillColorRGB(*(NAVY if header or section else (0.08, 0.09, 0.12)))
        if total:
            c.setStrokeColorRGB(0.75, 0.78, 0.83)
            c.setLineWidth(0.6)
            for x in cols:
                c.line(x - 30 * mm, y + 10, x, y + 10)
        c.drawString(left + (0 if bold else 4 * mm), y, label)
        for x, v in zip(cols, vals):
            if v:
                c.drawRightString(x, y, v)
        y -= 17


def annual_report(path: Path) -> None:
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setTitle("Harbor Retail Group - Annual Report 2025 (extract)")
    W, H = A4

    # Page 1: narrative text, no table.
    c.setFont("Helvetica-Bold", 20)
    c.setFillColorRGB(*NAVY)
    c.drawString(22 * mm, H - 35 * mm, "Harbor Retail Group")
    c.setFont("Helvetica", 12)
    c.drawString(22 * mm, H - 44 * mm, "Annual Report 2025 - Financial Statements (extract)")
    c.setFillColorRGB(0.1, 0.1, 0.1)
    c.setFont("Helvetica", 10.5)
    text = c.beginText(22 * mm, H - 62 * mm)
    for line in [
        "This extract contains the consolidated balance sheet and the statement of",
        "profit or loss for the year ended 31 March 2025. Figures are illustrative and",
        "were prepared to test TabuLens; two of them contain deliberate errors.",
    ]:
        text.textLine(line)
    c.drawText(text)
    c.showPage()

    # Page 2: balance sheet with a planted error.
    bs = copy.deepcopy(_BALANCE_SHEET)
    bs[4][1] = "1,680"            # Inventories 2025: Total current assets no longer adds up
    _table(c, "Consolidated Balance Sheet as at 31 March", bs, H - 30 * mm)
    c.showPage()

    # Page 3: income statement with a planted error.
    inc = copy.deepcopy(_INCOME)
    inc[9][1] = "2,520"           # Net profit FY2025 should be 2,250
    _table(c, "Statement of Profit or Loss", inc, H - 30 * mm)
    c.showPage()
    c.save()


def scanned(path: Path, png: Path) -> None:
    W, H = A4
    c = canvas.Canvas(str(path), pagesize=A4)
    c.drawImage(str(png), 10 * mm, 30 * mm, width=W - 20 * mm, height=H - 50 * mm, preserveAspectRatio=True)
    c.showPage()
    c.save()


def main() -> None:
    first = OUT_DIRS[0]
    first.mkdir(parents=True, exist_ok=True)
    annual_report(first / "annual_report_extract.pdf")
    scanned(first / "scanned_balance_sheet.pdf", first / "balance_sheet_clean.png")
    for out in OUT_DIRS[1:]:
        out.mkdir(parents=True, exist_ok=True)
        for name in ("annual_report_extract.pdf", "scanned_balance_sheet.pdf"):
            shutil.copy(first / name, out / name)
    print("wrote annual_report_extract.pdf, scanned_balance_sheet.pdf")


if __name__ == "__main__":
    main()

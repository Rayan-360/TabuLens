"""Render financial-statement table images (balance sheet, income statement).

Used for demo samples now, and as the starting point for the synthetic
evaluation dataset later (render many statements, plant known errors).

    cd backend
    python scripts/make_statement_samples.py
writes PNGs to ../imgs/ and ../frontend/public/samples/.
"""

from __future__ import annotations

import copy
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.table_reasoner import _BALANCE_SHEET, _INCOME  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUT_DIRS = [ROOT / "imgs", ROOT / "frontend" / "public" / "samples"]

FONT = "C:/Windows/Fonts/arial.ttf"
FONT_BOLD = "C:/Windows/Fonts/arialbd.ttf"
INK, MUTED, RULE, NAVY = (20, 24, 32), (95, 104, 118), (205, 211, 222), (30, 55, 95)


def _font(size: int, bold: bool = False):
    try:
        return ImageFont.truetype(FONT_BOLD if bold else FONT, size)
    except OSError:
        return ImageFont.load_default()


def render(title: str, company: str, unit: str, rows: list[list[str]], path_name: str) -> None:
    W, left, right = 820, 56, 764
    col_x = [right - 130, right]                       # right edges of the two value columns
    row_h = 30
    H = 190 + row_h * len(rows) + 90
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)

    d.text((left, 48), company, font=_font(26, True), fill=NAVY)
    d.text((left, 86), title, font=_font(17, True), fill=INK)
    d.text((left, 112), unit, font=_font(14), fill=MUTED)

    y = 160
    d.line((left, y - 8, right, y - 8), fill=NAVY, width=2)
    totals = ("total", "gross profit", "operating profit", "net profit")
    for i, row in enumerate(rows):
        label, vals = row[0], row[1:]
        is_header = i == 0
        is_section = not is_header and all(not v for v in vals)
        is_total = any(w in label.lower() for w in totals)
        bold = is_header or is_section or is_total
        f = _font(15, bold)
        indent = 0 if (is_header or is_section or is_total) else 18
        if is_total:
            for x in col_x:
                d.line((x - 90, y - 4, x, y - 4), fill=RULE if "total assets" not in label.lower() else INK, width=1)
        d.text((left + indent, y), label, font=f, fill=NAVY if is_section or is_header else INK)
        for x, v in zip(col_x, vals):
            if v:
                w = d.textlength(v, font=f)
                d.text((x - w, y), v, font=f, fill=NAVY if is_header else INK)
        if is_header:
            d.line((left, y + 24, right, y + 24), fill=RULE, width=1)
        y += row_h

    d.text((left, H - 46), "Figures are illustrative. Prepared for TabuLens testing.", font=_font(12), fill=MUTED)
    for out in OUT_DIRS:
        out.mkdir(parents=True, exist_ok=True)
        img.save(out / path_name)
    print("wrote", path_name)


def main() -> None:
    render("Balance Sheet as at 31 March", "Northwind Industries Ltd",
           "(USD thousands)", _BALANCE_SHEET, "balance_sheet_clean.png")

    bs_err = copy.deepcopy(_BALANCE_SHEET)
    bs_err[4][1] = "1,680"            # Inventories 2025 printed wrong: totals no longer add up
    render("Balance Sheet as at 31 March", "Harbor Retail Group",
           "(USD thousands)", bs_err, "balance_sheet_error.png")

    inc_err = copy.deepcopy(_INCOME)
    inc_err[9][1] = "2,520"           # Net profit FY2025 wrong (should be 2,250)
    render("Statement of Profit or Loss", "Blue Peak Software Inc",
           "(USD thousands)", inc_err, "income_statement_error.png")

    # No totals, so no arithmetic check applies: only anomaly detection can notice the
    # extra digit (2025 sales should be 12,400).
    render("Financial Highlights", "Cedar Lane Foods Ltd", "(USD thousands)", [
        ["", "2025", "2024"],
        ["Net sales", "124,000", "10,900"],
        ["Research and development", "1,150", "1,080"],
        ["Cash and equivalents", "2,310", "2,140"],
        ["Long-term borrowings", "4,200", "4,500"],
        ["Capital expenditure", "1,620", "1,490"],
    ], "highlights_extra_digit.png")


if __name__ == "__main__":
    main()

"""Self-check of how cell pictures are prepared for reading. No models, no GPU.

    cd backend
    python scripts/check_reading.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from app.core.tatr_extractor import clean_cell, _dedupe, _tight, Box, _column_lines, _split_number_rows, _table_ink, _voted_rows, _white_paper, _without_specks
from app.core.tatr_extractor import _line_pictures as line_pictures  # noqa: E402


def page(w=400, h=24):
    im = Image.new("RGB", (w, h), "white")
    return im, ImageDraw.Draw(im)


def block(d, x, top=6, bottom=17, w=6):
    """A stand-in for a digit: a filled box."""
    d.rectangle((x, top, x + w - 1, bottom), fill="black")


def _line_pictures(im):
    return line_pictures(im, _table_ink(im, im.height))


def ink(im):
    return int((np.asarray(im.convert("L")) < 195).sum())


# Leader dots go; the number stays whole, and its picture is no longer very wide.
im, d = page()
for x in range(10, 300, 8):
    d.rectangle((x, 16, x + 1, 17), fill="black")
for x in (340, 348, 358, 366):
    block(d, x)
d.rectangle((355, 16, 356, 17), fill="black")            # a decimal point is a single dot: kept
[out] = _line_pictures(im)
assert ink(out) == 4 * 6 * 12 + 4, "the four digits and the decimal point, nothing else"
assert out.width < 40, out.size

# Dots after a label go too.
im, d = page()
for x in (10, 18, 26):
    block(d, x)
for x in range(50, 390, 8):
    d.rectangle((x, 16, x + 1, 17), fill="black")
[out] = _line_pictures(im)
assert ink(out) == 3 * 6 * 12 and out.width < 40

# In small print a thin "1" has as little ink as a speck, but it is as tall as the other text.
mask = np.zeros((60, 60), dtype=bool)
mask[5:13, 5:20] = mask[25:33, 10] = mask[45:48, 10:13] = True            # a number, a "1", a speck
lines = [(0, 0, 5, 13), (1, 0, 25, 33), (2, 0, 45, 48)]
assert _without_specks(mask, [(0, 60)], lines) == lines[:2]
assert _without_specks(mask, [(0, 60)], lines[2:]) == [], "nothing to compare a speck with"

# A cell with nothing but dots is empty; a lone dash is not.
im, d = page()
for x in range(10, 100, 8):
    d.rectangle((x, 16, x + 1, 17), fill="black")
assert _line_pictures(im) == []
im, d = page()
d.rectangle((40, 11, 48, 12), fill="black")
assert len(_line_pictures(im)) == 1

# "$          1,234": the empty gap shrinks, no ink is lost.
im, d = page()
for x in (5, 300, 308, 316):
    block(d, x)
[out] = _line_pictures(im)
assert ink(out) == 4 * 6 * 12 and out.width < 50, out.size

# The border grows with the text instead of being a fixed size.
for size in (10, 40):
    im = Image.new("RGB", (300, 100), "white")
    ImageDraw.Draw(im).rectangle((50, 20, 50 + 3 * size, 20 + size - 1), fill="black")
    [out] = _line_pictures(im)
    assert out.height <= 1.25 * size, (size, out.size)

# Very long text is read in parts, in order, and never cut inside a word.
im, d = page(w=900)
for x in range(5, 880, 7):
    if x % 49 != 5:                                      # one gap every seven letters
        block(d, x, w=4)
parts = _line_pictures(im)
assert len(parts) > 1 and sum(map(ink, parts)) == ink(im)
assert all(p.width <= 16 * 12 for p in parts), [p.size for p in parts]

# A tall thin "1" or "l" is text even when the crop is cut exactly to its height; a line much
# longer than a row is tall is a table border.
im, d = page(w=60, h=90)
d.rectangle((20, 30, 21, 44), fill="black")
d.rectangle((50, 0, 50, 89), fill="black")
mask = _table_ink(im, 20)
assert mask[30:45, 20:22].all() and not mask[:, 50].any()
[out] = line_pictures(im.crop((0, 30, 60, 45)), mask[30:45])
assert ink(out) == 2 * 15

# A row edge that slices through a line does not cut it: the whole line goes to one row.
im, d = page(w=80, h=90)
for y in (10, 40, 70):
    block(d, 30, top=y, bottom=y + 11)
    block(d, 38, top=y, bottom=y + 11)
mask = _table_ink(im, 30)
assert _column_lines(mask, [(0, 18), (18, 47), (47, 90)]) == [[(10, 22)], [(40, 52)], [(70, 82)]]
# A wrapped cell keeps both of its lines, in order, and text outside every row is left out.
assert _column_lines(mask, [(0, 55)]) == [[(10, 22), (40, 52)]]
assert _column_lines(np.zeros((90, 80), dtype=bool), [(0, 90)]) == [[]]

# Rows that hold many lines each: ordinary text there is small next to the row, but still text.
im, d = page(w=80, h=200)
for y in range(5, 190, 14):
    block(d, 30, top=y, bottom=y + 8)
found = _column_lines(_table_ink(im, 100), [(0, 100), (100, 200)])
assert [len(f) for f in found] == [7, 7], found

# An underline is not text, even when it is much shorter than the cell; a dash is.
im, d = page(w=300, h=40)
d.rectangle((200, 30, 260, 31), fill="black")
d.rectangle((210, 15, 218, 16), fill="black")
mask = _table_ink(im, 30)
assert not mask[30:32].any() and mask[15:17].any()

# One leftover leader dot before a number with a thousands comma goes; a real decimal stays.
for raw, clean in ((".83,472", "83,472"), ("$ .1,426", "$ 1,426"), ("(.1,426)", "(1,426)"), (".97", ".97"), ("0.835", "0.835")):
    assert clean_cell(raw) == clean, (raw, clean_cell(raw))

# Pale text counts as text, on white and on a tinted background; faint picture noise does not.
for back, text, found in ((255, 0, True), (255, 180, True), (225, 60, True), (255, 235, False)):
    im = Image.new("RGB", (80, 30), (back,) * 3)
    ImageDraw.Draw(im).rectangle((30, 10, 33, 20), fill=(text,) * 3)
    assert _table_ink(im, 20).any() == found, (back, text)
# The soft edge of a pale letter is kept, the same grey beside a black one is not.
for text, found in ((180, True), (0, False)):
    im = Image.new("RGB", (80, 30), "white")
    ImageDraw.Draw(im).rectangle((30, 10, 33, 20), fill=(text,) * 3)
    ImageDraw.Draw(im).rectangle((34, 10, 34, 20), fill=(215,) * 3)
    assert _table_ink(im, 20)[15, 34] == found, text

# Rows are built from the text lines, and the boxes vote on which lines belong together.
profile = np.zeros(120, dtype=int)
for y in (10, 30, 50, 70):
    profile[y:y + 10] = 5
wrong = [Box("table row", 0.9, 0, a, 80, b) for a, b in ((5, 45), (45, 65), (65, 85))]     # joins the first two
votes = [(b.y0, b.y1, b.score) for b in wrong] + [(5, 25, 0.9), (25, 45, 0.9), (5, 25, 0.8), (25, 45, 0.8)]
assert _voted_rows(profile, wrong, votes) == [(5, 25), (25, 45), (45, 65), (65, 85)]
assert len(_voted_rows(profile, wrong, votes[:3])) == 3, "nobody disagrees: the two lines stay one row"


# A grainy scan gets plain white paper and keeps its text; a clean picture is not touched.
im, d = page(200, 60)
block(d, 50)
assert _white_paper(im) is im
grainy = Image.fromarray((np.asarray(im) * 0.85 + 25 + np.random.default_rng(0).normal(0, 9, (60, 200, 1))).clip(0, 255).astype(np.uint8))
out = np.asarray(_white_paper(grainy).convert("L"))
assert (out[:, 80:] == 255).mean() > 0.97 and out[8:16, 51:55].max() < 60

# An unsure row counts only where no surer row is.
sure, unsure, double = (Box("table row", p, 0, a, 80, b) for p, a, b in ((0.9, 5, 25), (0.2, 26, 45), (0.3, 8, 27)))
assert _dedupe([unsure, double, sure], "y") == [sure, unsure]


def split(*row):
    """Each cell is a list of texts, one per line, 20 pixels apart."""
    grid = [[[(20 * i, 20 * i + 10, t, 1.0) for i, t in enumerate(cell)] for cell in row]]
    return [[[l[2] for l in cell] for cell in r] for r in _split_number_rows(grid)]


# Two numbers under each other are two rows, and the labels go with them.
assert split(["Rent", "Tax"], ["1,200", "(35)"], ["$ 900", "4.5%"]) == [
    [["Rent"], ["1,200"], ["$ 900"]], [["Tax"], ["(35)"], ["4.5%"]]]
# Dashes count as values, and one misread column does not stop the rest.
assert len(split(["Interest", "Refinancing"], ["678,155", "6,300"], ["-", "-"], ["6,943", "g6 x"])) == 2
assert len(split(["Interest", "Refinancing"], ["-", "-"], ["-", "-"])) == 1, "dashes alone prove nothing"
# A range or a pair of numbers is one value.
assert len(split(["Machinery", "Furniture"], ["3\u201310", "5-10"])) == 2
assert len(split(["Cost", "Rate"], ["10%/(10)%", "0.25%/(0.25)%"], ["$29/$(29)", "$(29)/$32"])) == 2
# One number beside a wrapped label is one row. So are stacked headings and years.
for same in ((["Net cash from", "operations"], ["1,200"]), (["Year ended", "December 31,"], ["2012", "2011"]),
             (["Season", "ended"], ["2011-12", "2010-2011"]), (["A", "B"], ["1", "2"], ["7"]), (["1", "2"], ["Rent"])):
    assert split(*same) == [[list(c) for c in same]]


# A number's box fits its own text, wherever the cell is.
page = Image.new("RGB", (200, 60), "white")
ImageDraw.Draw(page).rectangle((120, 20, 139, 31), fill="black")
ink = _table_ink(page, 30)
assert _tight(ink, 100, 10, 190, 50) == [120, 20, 140, 32], _tight(ink, 100, 10, 190, 50)
assert _tight(ink, 0, 0, 90, 60) is None


# Every word of a PDF stands where it is printed, also when the page is cropped or turned.
import io  # noqa: E402

import pypdfium2  # noqa: E402

from app.core import document  # noqa: E402

SAMPLE = Path(__file__).resolve().parents[2] / "imgs" / "annual_report_extract.pdf"
for turn in (0, 90, 180, 270):
    for paper, crop in ((None, None), (None, (30, 60, 555, 820)), (None, (-50, -50, 700, 900)), ((20, 30, 590, 835), (40, 50, 560, 825))):
        pdf = pypdfium2.PdfDocument(SAMPLE)
        pdf[1].set_rotation(turn)
        if paper:
            pdf[1].set_mediabox(*paper)
        if crop:
            pdf[1].set_cropbox(*crop)
        saved = io.BytesIO()
        pdf.save(saved)
        pdf.close()
        sheet = document.load(saved.getvalue())[0][1]
        dark = np.asarray(sheet.image.convert("L")) < 140
        assert len(sheet.words) > 80 and all(
            dark[max(0, int(w["y0"])):int(w["y1"]) + 1, max(0, int(w["x0"])):int(w["x1"]) + 1].any() for w in sheet.words), (turn, paper, crop)

# A phone photo is turned upright, and black text on a see-through background stays readable.
saved, tag = io.BytesIO(), Image.Exif()
tag[274] = 6
Image.new("RGB", (40, 20), "white").save(saved, "JPEG", exif=tag)
assert document.load(saved.getvalue())[0][0].image.size == (20, 40)
saved, clear = io.BytesIO(), Image.new("RGBA", (40, 20), (0, 0, 0, 0))
clear.paste((0, 0, 0, 255), (5, 5, 10, 10))
clear.save(saved, "PNG")
image = document.load(saved.getvalue())[0][0].image
assert image.getpixel((0, 0)) == (255, 255, 255) and image.getpixel((7, 7)) == (0, 0, 0)
print("reading: all checks passed")

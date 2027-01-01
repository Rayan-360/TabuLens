"""Extraction layer: Table Transformer (TATR) + TrOCR, fully local.

This is the extractor from the proposed design (Review-II, "Extraction Layer"):

  1. TableDetector      - TATR detection model finds table regions in the page.
  2. StructureDetector  - TATR structure model finds rows and columns in each table.
  3. OCRProcessor       - TrOCR reads the text of every cell (row x column box).

Output is a plain grid of strings with a per-cell confidence, no financial
meaning yet. Mapping the grid to fields (qty, price, totals, ...) is the
Structuring Layer (step 2), kept separate on purpose.

All models are pretrained Microsoft checkpoints from Hugging Face; no API key,
no training. First run downloads them (~1.6 GB total) into the HF cache.

Run on one image:
    cd backend
    python -m app.core.tatr_extractor ../imgs/invoice_clean.png
"""

from __future__ import annotations

import logging
import math
import os
import re
import statistics
import sys
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

os.environ.setdefault("USE_TF", "0")  # PyTorch only; skip TensorFlow if it's installed

import torch
from PIL import Image, ImageFilter, ImageOps
from torchvision import transforms

log = logging.getLogger("tabulens")

DETECTION_MODEL = "microsoft/table-transformer-detection"
STRUCTURE_MODEL = "microsoft/table-structure-recognition-v1.1-all"
OCR_MODEL = "microsoft/trocr-base-printed"
# OCR_MODEL trained further on financial tables (scripts/train_reader.py). Too big for git; without it, OCR_MODEL reads.
READER = Path(__file__).resolve().parents[2] / "models" / "reader"

DETECT_THRESHOLD = 0.7   # min score for a detected table
STRUCT_THRESHOLD = 0.5   # min score for a row / column
WEAK_ROW = 0.2           # min score for a row where no surer row is: text in no row would be lost
TABLE_PAD = 40           # px added around a detected table before structure recognition
OCR_BATCH = 64           # max cell crops per TrOCR call
# How a line of text is prepared for reading. All sizes are fractions of the text height.
MIN_TEXT_HEIGHT = 6      # px; below this there is too little detail to read reliably
LINE_MARGIN = 0.1        # white border around the text
MAX_GAP = 0.6            # empty space between words is shortened to this
MAX_WIDTH = 14           # text wider than this is read in parts

DEVICE = "cuda" if torch.cuda.is_available() else "cpu"


# ---------------------------------------------------------------- models

@lru_cache(maxsize=1)
def _models():
    """Load all three models once (lazy, cached)."""
    from transformers import (
        TableTransformerForObjectDetection,
        TrOCRProcessor,
        VisionEncoderDecoderModel,
    )
    from transformers.utils import logging as hf_logging

    hf_logging.set_verbosity_error()  # hide expected "unused weights" warnings

    det = TableTransformerForObjectDetection.from_pretrained(DETECTION_MODEL).to(DEVICE).eval()
    struct = TableTransformerForObjectDetection.from_pretrained(STRUCTURE_MODEL).to(DEVICE).eval()
    ocr_proc = TrOCRProcessor.from_pretrained(OCR_MODEL)
    own = (READER / "model.safetensors").exists()
    log.info("text reader: %s", READER if own else OCR_MODEL)
    ocr = VisionEncoderDecoderModel.from_pretrained(READER if own else OCR_MODEL).to(DEVICE).eval()
    # The checkpoint ships with this off, which recomputes the whole text for every new token.
    # Same output, about three times faster.
    ocr.config.decoder.use_cache = ocr.generation_config.use_cache = True
    return det, struct, ocr_proc, ocr


def release_memory() -> None:
    """Give back GPU memory PyTorch keeps for reuse; the models stay loaded."""
    if DEVICE == "cuda":
        torch.cuda.empty_cache()


class _MaxResize:
    """Resize so the longer side equals max_size (as in the TATR reference code)."""

    def __init__(self, max_size: int):
        self.max_size = max_size

    def __call__(self, image: Image.Image) -> Image.Image:
        w, h = image.size
        scale = self.max_size / max(w, h)
        return image.resize((round(w * scale), round(h * scale)))


def _transform(max_size: int):
    return transforms.Compose([
        _MaxResize(max_size),
        transforms.ToTensor(),
        transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
    ])


_DETECT_TF = _transform(800)
_STRUCT_TF = _transform(1000)


# ---------------------------------------------------------------- detection helpers

@dataclass
class Box:
    label: str
    score: float
    x0: float
    y0: float
    x1: float
    y1: float

    def area(self) -> float:
        return max(0.0, self.x1 - self.x0) * max(0.0, self.y1 - self.y0)


def _run_detr(model, image: Image.Image, tf, threshold: float) -> list[Box]:
    """Run a TATR model and return boxes in the image's pixel coordinates."""
    pixel_values = tf(image).unsqueeze(0).to(DEVICE)
    with torch.no_grad():
        out = model(pixel_values)

    probs = out.logits.softmax(-1)[0, :, :-1]          # drop the "no object" class
    scores, labels = probs.max(-1)
    w, h = image.size
    boxes = out.pred_boxes[0]                          # (cx, cy, bw, bh), normalised

    id2label = model.config.id2label
    result = []
    for score, label, (cx, cy, bw, bh) in zip(scores.tolist(), labels.tolist(), boxes.tolist()):
        if score < threshold:
            continue
        result.append(Box(
            id2label[label], score,
            (cx - bw / 2) * w, (cy - bh / 2) * h,
            (cx + bw / 2) * w, (cy + bh / 2) * h,
        ))
    return result


def _iou_1d(a0: float, a1: float, b0: float, b1: float) -> float:
    inter = max(0.0, min(a1, b1) - max(a0, b0))
    union = max(a1, b1) - min(a0, b0)
    return inter / union if union > 0 else 0.0


def _covered(lo: float, hi: float, spans: list[tuple[float, float]]) -> float:
    """Fraction of [lo, hi] covered by the union of spans."""
    if hi <= lo:
        return 1.0
    cut = sorted((max(lo, a), min(hi, b)) for a, b in spans if b > lo and a < hi)
    total, end = 0.0, lo
    for a, b in cut:
        a = max(a, end)
        if b > a:
            total += b - a
            end = b
    return total / (hi - lo)


def _dedupe(boxes: list[Box], axis: str) -> list[Box]:
    """Drop rows (axis='y') or columns (axis='x') that duplicate stronger ones.

    Strongest first, a box is dropped when it mostly overlaps one kept box (IoU >= 0.5)
    OR when most of it is already covered by kept boxes together: a 'phantom' row
    straddling two real rows reads half of each and garbles both.
    """
    span = (lambda b: (b.y0, b.y1)) if axis == "y" else (lambda b: (b.x0, b.x1))
    kept: list[Box] = []
    for b in sorted(boxes, key=lambda b: -b.score):
        lo, hi = span(b)
        spans = [span(k) for k in kept]
        if all(_iou_1d(lo, hi, *s) < 0.5 for s in spans) and _covered(lo, hi, spans) < 0.6:
            kept.append(b)
    return sorted(kept, key=lambda b: span(b)[0])


# ---------------------------------------------------------------- OCR

def _text_marks(ink, height: int) -> list[tuple[int, int]]:
    """Left and right edge of every mark in a line of text, without its leader dots.

    Leader dots ("Net sales . . . . . 1,234") are three or more small, low marks in a row.
    A decimal point or comma stands alone between digits, so it is kept.
    """
    import numpy as np

    runs = _runs(ink.sum(axis=0), min_gap=1)
    if height <= 4 and len(runs) >= 3:
        return []                              # a line of nothing but dots
    is_dot = []
    for a, b in runs:
        ys = np.nonzero(ink[:, a:b].any(axis=1))[0]
        is_dot.append(ys[-1] - ys[0] + 1 <= max(2, 0.3 * height)
                      and b - a <= max(3, 0.35 * height) and ys[0] >= 0.45 * height)
    kept, i = [], 0
    while i < len(runs):
        j = i
        while j < len(runs) and is_dot[j]:
            j += 1
        if j - i < 3:                          # not leader dots: keep them and the mark that follows
            j = max(j, i + 1)
            kept += runs[i:j]
        i = j
    return kept


def _line_pictures(line: Image.Image, ink) -> list[Image.Image]:
    """One line of text and its ink mask (_table_ink) -> the picture(s) TrOCR should read, in order.

    TrOCR squeezes every picture into the same small square, so space that is not text costs
    detail: across a wide cell the digits are crushed, and with a thick border the decimal
    points vanish. So leader dots are removed, empty gaps are shortened, the border is thin,
    and text that is still too wide is read in parts, split between words.
    A line of nothing but dots has no text, so it gives no picture.
    """
    import numpy as np

    ys, xs = np.nonzero(ink)
    if not len(xs):
        return [line]
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    line, ink, height = line.crop((x0, y0, x1, y1)), ink[y0:y1, x0:x1], y1 - y0

    words: list[list[int]] = []
    for a, b in _text_marks(ink, height):
        if words and a - words[-1][1] < max(2, 0.25 * height):
            words[-1][1] = b
        else:
            words.append([a, b])

    max_gap = max(3, round(MAX_GAP * height))
    margin = max(1, round(LINE_MARGIN * height))
    parts: list[list[tuple[int, int, int]]] = []   # each part: (left edge in the part, a, b)
    for a, b in words:
        if parts:
            left, _, prev_b = parts[-1][-1]
            left += prev_b - parts[-1][-1][1] + min(max_gap, a - prev_b)
            if left + b - a <= MAX_WIDTH * height:
                parts[-1].append((left, a, b))
                continue
        parts.append([(0, a, b)])

    pictures = []
    for part in parts:
        left, a, b = part[-1]
        pic = Image.new("RGB", (left + b - a + 2 * margin, height + 2 * margin), "white")
        for left, a, b in part:
            pic.paste(line.crop((a, 0, b, height)), (margin + left, margin))
        pictures.append(pic)
    return pictures


def _ocr(crops: list[Image.Image]) -> list[tuple[str, float]]:
    """TrOCR a batch of text-line pictures -> [(text, confidence 0-1)]."""
    if len(crops) > OCR_BATCH:                 # big tables: bounded GPU memory per call
        # A batch takes as long as its longest text, so pictures of similar width go together.
        order = sorted(range(len(crops)), key=lambda i: crops[i].width / crops[i].height)
        out: list[tuple[str, float]] = [("", 0.0)] * len(crops)
        for n in range(0, len(order), OCR_BATCH):
            batch = order[n:n + OCR_BATCH]
            for i, result in zip(batch, _ocr([crops[i] for i in batch])):
                out[i] = result
        return out
    if not crops:
        return []
    _, _, proc, ocr = _models()
    # channels_last is stated because it cannot be guessed for a picture 1 or 3 pixels tall.
    pixel_values = proc(images=crops, return_tensors="pt",
                        input_data_format="channels_last").pixel_values.to(DEVICE)
    # Half precision on the GPU: about three times faster, and almost always the same text.
    with torch.no_grad(), torch.autocast(DEVICE, dtype=torch.float16, enabled=DEVICE == "cuda"):
        gen = ocr.generate(
            pixel_values, max_new_tokens=32,
            output_scores=True, return_dict_in_generate=True,
        )
    texts = proc.batch_decode(gen.sequences, skip_special_tokens=True)

    # Confidence = geometric mean of the chosen tokens' probabilities.
    logp = torch.stack(gen.scores, dim=1).float().log_softmax(-1)          # (batch, steps, vocab)
    gen_tokens = gen.sequences[:, 1:1 + logp.shape[1]]             # drop decoder start token
    token_logp = logp.gather(-1, gen_tokens.unsqueeze(-1)).squeeze(-1)
    pad_id = proc.tokenizer.pad_token_id
    confs = []
    for lp, toks in zip(token_logp, gen_tokens):
        mask = toks != pad_id
        confs.append(float(lp[mask].mean().exp()) if mask.any() else 0.0)
    return [(t.strip(), round(c, 3)) for t, c in zip(texts, confs)]


_LOOKALIKE = str.maketrans("lLIi|Oo", "1111100")


# A whole number in groups of three whose commas may have been read as dots: "15.120", "1,590.013".
# A genuine three-decimal amount looks the same but is very rare in these tables (1 in about 9,600 on
# the FinTabNet dev set). Percentages often have three decimals ("4.125%"), so they are left alone.
_THOUSANDS_RE = re.compile(r"(?<!\d)(?<!\d[.,])[1-9]\d{0,2}(?:[.,]\d{3})+(?![.,]?\d)(?!\)?\s*%)")


def clean_cell(text: str) -> str:
    """Fix classic OCR lookalike errors in numeric cells; leave text cells alone.

      'S 1,852' / 'S: 1,571' -> '$ 1,852'      ('$' read as 'S')
      'L573' / '(127L)'      -> '1573' / '(1271)'   (1 read as L/I/l, 0 as O)
      '.83,472' -> '83,472'                  (a leftover leader dot: no decimal point stands there)
      '... $15.120' / '1,590.013' -> '... $15,120' / '1,590,013'   (thousands comma read as a dot)
    """
    t = text.strip()
    digits = sum(ch.isdigit() for ch in t)
    letters = sum(ch.isalpha() for ch in t)
    if not digits or letters > max(2, digits // 2):
        return t                                                  # a text cell, e.g. "Level 1:"
    t = re.sub(r"^[Ss][:.;]?\s*(?=[(\d])", "$ ", t)
    t = re.sub(r"(?<=[\d,(])[lLIi|Oo]+|[lLIi|Oo]+(?=[\d,)])", lambda m: m.group().translate(_LOOKALIKE), t)
    t = re.sub(r"^([$(\s]*)\.\s?(?=\d{1,3}(?:,\d{3})+(?!\d))", r"\1", t)
    return _THOUSANDS_RE.sub(lambda m: m.group().replace(".", ","), t)


def _run_lengths(mask):
    """For every True pixel, the length of the unbroken horizontal run it is part of."""
    import numpy as np

    ahead = np.zeros(mask.shape, dtype=np.int32)
    run = np.zeros(mask.shape[0], dtype=np.int32)
    for x in range(mask.shape[1]):
        run = (run + 1) * mask[:, x]
        ahead[:, x] = run
    for x in range(mask.shape[1] - 2, -1, -1):
        both = mask[:, x] & mask[:, x + 1]
        ahead[both, x] = ahead[both, x + 1]
    return ahead


def _spread(image: Image.Image, kind, steps: int) -> Image.Image:
    for _ in range(steps):
        image = image.filter(kind(3))
    return image


def _white_paper(image: Image.Image) -> Image.Image:
    """A grainy scan with its paper made plain white; any other picture is returned as it is.

    The row and column model learned on clean pages and loses rows in the grain. Grain is measured
    in the quietest small squares, which hold bare paper: clean tables stay under 0.7, grainy ones are over 2.
    shortcut: one paper shade for the whole picture, so a shadow in a photo stays; do it per area if photos matter.
    """
    import numpy as np

    grey, n = np.asarray(image.convert("L"), dtype=float), 6
    h, w = (size // n for size in grey.shape)
    if not h or not w:
        return image
    squares = grey[:h * n, :w * n].reshape(h, n, w, n)
    spread = squares.std(axis=(1, 3))
    grain = np.percentile(spread, 10)
    white = np.median(squares.mean(axis=(1, 3))[spread <= grain]) - 6 * grain
    black = np.percentile(grey, 0.1)
    if grain < 1 or white - black < 30:
        return image
    return Image.fromarray(((grey - black) / (white - black) * 255).clip(0, 255).astype(np.uint8)).convert("RGB")


def _ink(crop: Image.Image, row_height: float):
    """Boolean ink mask: pixels clearly darker than the background around them.

    Pale text (light blue, grey) is far closer to its background than black text, so near pale
    text a smaller difference counts. Everywhere else it would only add picture noise.
    """
    import numpy as np

    grey = crop.convert("L")
    # Fill in everything thinner than about 2/3 of a row: letters go, shaded rows stay.
    steps = max(9, round(row_height / 3))
    background = _spread(_spread(grey, ImageFilter.MaxFilter, steps), ImageFilter.MinFilter, steps)
    contrast = np.clip(np.asarray(background).astype(int) - np.asarray(grey), 0, 255).astype(np.uint8)
    strongest = np.asarray(_spread(Image.fromarray(contrast), ImageFilter.MaxFilter, 8))   # nearby
    pale = (strongest >= 60) & (strongest < 130)
    dark = np.asarray(grey) < 195                # on a tinted background, letters stand out less
    return contrast >= np.where(pale | dark, 30, 60)


def _table_ink(crop: Image.Image, row_height: float):
    """Boolean ink mask of a whole table without its ruled lines.

    A stroke much longer than a row is tall is a border or an underline: no letter has one.
    """
    ink = _ink(crop, row_height)
    longest = max(24.0, 1.5 * row_height)
    return ink & (_run_lengths(ink) < longest) & (_run_lengths(ink.T).T < longest)


def _column_lines(ink, rows: list[tuple[float, float]]) -> list[list[tuple[int, int]]]:
    """Ink of one column + the rows' (top, bottom) -> each row's text lines, as (top, bottom).

    The rows found by the model are often a few pixels off, which slices through numbers. So
    the text lines come from the ink, and each whole line goes to the row it overlaps most.
    A wrapped cell simply gets several lines (TrOCR reads one line at a time).
    """
    import numpy as np

    profile = ink.sum(axis=1)
    smallest = 3                     # px; not tied to the row height, as a row may hold many lines
    out: list[list[tuple[int, int]]] = [[] for _ in rows]
    lines = [(a, b) for a, b in _runs(profile, min_gap=2) if b - a >= smallest]
    if not lines:
        return out
    usual = np.median([b - a for a, b in lines])
    for a, b in lines:
        overlap = [min(b, y1) - max(a, y0) for y0, y1 in rows]
        if max(overlap) <= 0:
            continue
        if b - a <= 1.7 * usual:
            out[int(np.argmax(overlap))].append((a, b))
            continue
        # Several lines that touch each other: the row edges are the only guide.
        for r, (y0, y1) in enumerate(rows):
            top, bottom = max(a, int(y0)), min(b, int(y1))
            if bottom - top >= smallest:
                out[r] += [(top + u, top + v) for u, v in _runs(profile[top:bottom], min_gap=2)
                           if v - u >= smallest]
    return out


# ---------------------------------------------------------------- rows

SLICE_ROWS = (10, 15)    # long tables are looked at again in slices of about this many rows
LONG_TABLE = 15          # rows; shorter tables are read well in one go
SLICE_OVERLAP = 3        # rows shared by neighbouring slices
SAME_ROW_WEIGHT = 1.5    # one box says "same row", but two boxes say "different rows"

Votes = list[tuple[float, float, float]]       # (top, bottom, score) of every row box


def _slice_votes(crop: Image.Image, rows: list[Box]) -> Votes:
    """Row boxes the structure model finds in overlapping slices of a long table.

    The model is much weaker on long tables: on FinTabNet dev it gets the number of rows wrong
    in 5% of tables with up to 10 rows, and in most of those with more than 40.
    """
    _, struct, _, _ = _models()
    votes: Votes = []
    for size in SLICE_ROWS:
        n = -(-len(rows) // size)
        if n < 2:
            continue
        for k in range(n):
            first = max(0, round(k * len(rows) / n) - SLICE_OVERLAP)
            last = min(len(rows), round((k + 1) * len(rows) / n) + SLICE_OVERLAP) - 1
            top = 0 if first == 0 else int(rows[first].y0)
            bottom = crop.height if last == len(rows) - 1 else int(rows[last].y1)
            part = ImageOps.expand(crop.crop((0, top, crop.width, bottom)), border=(0, TABLE_PAD), fill="white")
            for b in _run_detr(struct, part, _STRUCT_TF, STRUCT_THRESHOLD):
                y0, y1 = b.y0 + top - TABLE_PAD, b.y1 + top - TABLE_PAD
                cut = (first > 0 and y0 < top + 4) or (last < len(rows) - 1 and y1 > bottom - 4)
                if b.label == "table row" and not cut:
                    votes.append((y0, y1, b.score))
    return votes


def _voted_rows(profile, rows: list[Box], votes: Votes) -> list[tuple[float, float]]:
    """Rows built from the real text lines: neighbouring lines are one row if the boxes say so.

    profile is the ink per pixel row of the whole table. Lines that touch are parted at the
    edges of the model's rows. The rows returned meet halfway between their lines.
    """
    lo, hi = min(r.y0 for r in rows), max(r.y1 for r in rows)
    found = [(a, b) for a, b in _runs(profile, min_gap=1) if b - a >= 3 and lo - 3 <= (a + b) / 2 <= hi + 3]
    if not found:
        return [(r.y0, r.y1) for r in rows]
    usual = statistics.median(b - a for a, b in found)
    lines: list[tuple[int, int]] = []
    for a, b in found:
        start = a
        if b - a > 1.7 * usual:
            for cut in sorted({int(r.y0) for r in rows if a + 0.4 * usual < r.y0 < b - 0.4 * usual}):
                if cut - start >= 0.5 * usual:
                    lines.append((start, cut))
                    start = cut
        lines.append((start, b))

    groups = [[lines[0]]]
    for line in lines[1:]:
        above, here = sum(groups[-1][-1]) / 2, sum(line) / 2
        same = sum(s for y0, y1, s in votes if y0 <= above and here <= y1)
        apart = sum(s for y0, y1, s in votes if (y0 <= above <= y1) != (y0 <= here <= y1))
        if same * SAME_ROW_WEIGHT > apart:
            groups[-1].append(line)
        else:
            groups.append([line])
    edges = [lo] + [(a[-1][1] + b[0][0]) / 2 for a, b in zip(groups, groups[1:])] + [hi]
    edges[0], edges[-1] = min(lo, groups[0][0][0]), max(hi, groups[-1][-1][1])
    return list(zip(edges, edges[1:]))


_NUMBER = r"[\s$\u20ac\u00a3(+-]*\d[\d,.]*\s*[)%]*\s*"
_ONE_VALUE_RE = re.compile(rf"{_NUMBER}(?:[-\u2013/]{_NUMBER})?")      # also a range "3-10" or a pair "$29/$(29)"
_NO_VALUE_RE = re.compile(r"[\s$.:]*[-\u2013\u2014]+[\s%]*")          # a dash stands for "nothing"
_DIGIT_RE = re.compile(r"\d")
_YEAR_RE = re.compile(r"(?:19|20)\d\d(?:\s?[-\u2013/]\s?(?:19|20)?\d\d)?")

CellLine = tuple[int, int, str, float]         # (top, bottom, text, confidence)


def _split_number_rows(grid: list[list[list[CellLine]]]) -> list[list[list[CellLine]]]:
    """A cell holds one value, so a row whose cells hold two under each other is really two rows.

    grid[row][column] is the cell's text lines. A row is split when most of its columns with
    numbers or dashes hold the same count of them, and at least one holds real numbers. Years
    are left alone: headings may stack them.
    """
    out = []
    for row in grid:
        stacks, real = [], False
        for cell in row[1:]:                             # the first column holds the labels
            values = [l for l in cell if _ONE_VALUE_RE.fullmatch(clean_cell(l[2])) or _NO_VALUE_RE.fullmatch(l[2])]
            if values and not all(_YEAR_RE.fullmatch(l[2].strip()) for l in values):
                stacks.append(values)
                real |= len(values) > 1 and all(_DIGIT_RE.search(l[2]) for l in values)
        count = Counter(map(len, stacks)).most_common(1)[0][0] if stacks else 0
        agree = [s for s in stacks if len(s) == count]
        if count < 2 or not real or len(agree) * 2 <= len(stacks):
            out.append(row)
            continue
        cuts = [(max(s[i][1] for s in agree) + min(s[i + 1][0] for s in agree)) / 2 for i in range(count - 1)]
        new = [[[] for _ in row] for _ in range(len(cuts) + 1)]
        for c, cell in enumerate(row):
            for line in cell:
                new[sum((line[0] + line[1]) / 2 > cut for cut in cuts)][c].append(line)
        out += new
    return out




def _tight(ink, x0: float, y0: float, x1: float, y1: float) -> list[int] | None:
    """The smallest box round the text inside this one. None when there is no text."""
    x0, y0 = max(0, int(x0)), max(0, int(y0))
    part = ink[y0:int(y1), x0:int(x1)]
    down, across = part.any(axis=1).nonzero()[0], part.any(axis=0).nonzero()[0]
    if not len(down):
        return None
    return [x0 + int(across[0]), y0 + int(down[0]), x0 + int(across[-1]) + 1, y0 + int(down[-1]) + 1]


def _without_specks(ink, spans: list[tuple[int, int]],
                    lines: list[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
    """The lines (row, column, top, bottom) that hold text.

    A speck has little ink. So has a thin "1" in small print, but it is as tall as the text around it.
    """
    amounts = [ink[top:bottom, slice(*spans[c])].sum() for _, c, top, bottom in lines]
    tall = 0.8 * statistics.median([b - a for (_, _, a, b), n in zip(lines, amounts) if n >= 12] or [math.inf])
    return [line for line, n in zip(lines, amounts) if n >= 12 or line[3] - line[2] >= tall]


TextFn = Callable[[tuple[float, float, float, float]], "str | None"]


def _read_crop(crop: Image.Image, text_fn: TextFn | None = None,
               offset: tuple[float, float] = (0, 0)) -> dict:
    """Table crop -> {"cells", "confidence", "boxes", "small_text"}: its structure and the text of every cell.

    text_fn(box in page-image pixels) returns a digital PDF's own text for that box;
    offset is the crop's top-left corner in the page image. Without text_fn, cells are OCR'd.
    boxes[row][column] is where the text stands, in page-image pixels, or None for an empty cell.
    """
    def result(cells, conf, boxes, small=False):
        ox, oy = offset
        moved = [[b and [b[0] + ox, b[1] + oy, b[2] + ox, b[3] + oy] for b in row] for row in boxes]
        return {"cells": cells, "confidence": conf, "boxes": moved, "small_text": small,
                "source": "ocr" if text_fn is None else "pdf-text"}

    _, struct, _, _ = _models()
    parts = _run_detr(struct, crop, _STRUCT_TF, WEAK_ROW)
    rows = _dedupe([p for p in parts if p.label == "table row"], "y")
    parts = [p for p in parts if p.score >= STRUCT_THRESHOLD or p in rows]
    cols = _dedupe([p for p in parts if p.label == "table column" and p.score >= STRUCT_THRESHOLD], "x")

    if not rows or not cols:
        return result(*([[blank for _ in cols] for _ in rows] for blank in ("", 1.0, None)))

    ink = _table_ink(crop, statistics.median(row.y1 - row.y0 for row in rows))
    spans = [(max(0, int(col.x0)), min(crop.width, int(col.x1))) for col in cols]
    row_spans = [(row.y0, row.y1) for row in rows]
    boxes = [(p.y0, p.y1, p.score) for p in parts if p.label == "table row"]
    if len(rows) >= LONG_TABLE and len(boxes) > len(rows):       # its row boxes contradict each other
        profile = ink[:, min(a for a, _ in spans):max(b for _, b in spans)].sum(axis=1)
        row_spans = _voted_rows(profile, rows, boxes + _slice_votes(crop, rows))

    if text_fn is not None:
        # Digital PDF: the exact text is in the file, no OCR needed.
        ox, oy = offset
        cells = [[text_fn((col.x0 + ox, y0 + oy, col.x1 + ox, y1 + oy)) or ""
                  if col.x1 - col.x0 >= 4 and y1 - y0 >= 4 else "" for col in cols] for y0, y1 in row_spans]
        boxes = [[_tight(ink, a, y0, b, y1) for a, b in spans] for y0, y1 in row_spans]
        texts = [bool(text) for row, marks in zip(cells, boxes) for text, mark in zip(row, marks) if mark]
        if sum(texts) * 2 >= len(texts):
            boxes = [[mark if text else None for text, mark in zip(row, marks)] for row, marks in zip(cells, boxes)]
            return result(cells, [[1.0 for _ in cols] for _ in cells], boxes)
        text_fn = None                             # a scan with only a typed footer: read the picture instead

    pictures, owners = [], []                                    # owner: (row, column, top, bottom)
    lines = [(r, c, top, bottom) for c, (x0, x1) in enumerate(spans) if x1 - x0 >= 4
             for r, found in enumerate(_column_lines(ink[:, x0:x1], row_spans)) for top, bottom in found]
    kept = {line[0] for line in lines}
    for owner in _without_specks(ink, spans, lines):
        r, c, top, bottom = owner
        (x0, x1), y0, y1 = spans[c], max(0, top - 1), min(crop.height, bottom + 1)
        found = _line_pictures(crop.crop((x0, y0, x1, y1)), ink[y0:y1, x0:x1])
        pictures += found
        owners += [owner] * len(found)

    heights = [bottom - top for _, _, top, bottom in dict.fromkeys(owners)]
    small = bool(heights) and statistics.median(heights) < MIN_TEXT_HEIGHT

    # The parts of a very wide line are joined again; a line is as sure as its weakest part.
    read: dict[tuple[int, int, int, int], tuple[str, float]] = {}
    for owner, (text, p) in zip(owners, _ocr(pictures)):
        before, q = read.get(owner, ("", 1.0))
        read[owner] = (f"{before} {text}".strip(), min(p, q))

    # A row without a single line of text is not a row: the model sometimes finds one too many.
    grid: list[list[list[CellLine]]] = [[[] for _ in cols] for _ in row_spans]
    for (r, c, top, bottom), (text, p) in read.items():
        grid[r][c].append((top, bottom, text, p))
    grid = _split_number_rows([row for r, row in enumerate(grid) if r in kept])
    cells = [[clean_cell(" ".join(l[2] for l in cell if l[2])) for cell in row] for row in grid]
    conf = [[min((l[3] for l in cell), default=1.0) for cell in row] for row in grid]
    boxes = [[_tight(ink, x0, min(l[0] for l in cell), x1, max(l[1] for l in cell)) if text else None
              for (x0, x1), cell, text in zip(spans, row, texts)] for row, texts in zip(grid, cells)]
    return result(cells, conf, boxes, small)


# ---------------------------------------------------------------- public API

def read_table(image: Image.Image) -> dict:
    """An image that is already just the table (e.g. FinTabNet crops): skip detection.

    Returns {"cells", "confidence", "boxes", "small_text"}, the same as one entry of extract_tables().
    """
    crop = ImageOps.expand(_white_paper(image.convert("RGB")), border=TABLE_PAD, fill="white")
    return _read_crop(crop, offset=(-TABLE_PAD, -TABLE_PAD))


def extract_tables(image: Image.Image, text_fn: TextFn | None = None) -> list[dict]:
    """Page image -> list of tables.

    text_fn: a digital PDF page's text lookup (document.Page.text_in); None = OCR.

    Each table: {
      "bbox": [x0, y0, x1, y1],          # in the page image
      "score": float,                    # table detection confidence
      "cells": [[str, ...], ...],        # rows x columns
      "confidence": [[float, ...], ...], # per cell: TrOCR confidence, 1.0 for PDF text / blank
      "boxes": [[[x0, y0, x1, y1] | None, ...], ...],   # where each cell's text stands, page pixels
      "small_text": bool,                # letters too small to read reliably
      "source": "pdf-text" | "ocr",
    }
    """
    image = _white_paper(image.convert("RGB"))
    det, struct, _, _ = _models()

    tables = [b for b in _run_detr(det, image, _DETECT_TF, DETECT_THRESHOLD) if b.label == "table"]
    results = []
    for t in sorted(tables, key=lambda b: b.y0):
        # Crop the table with padding, then find its rows and columns.
        x0, y0 = max(0, t.x0 - TABLE_PAD), max(0, t.y0 - TABLE_PAD)
        x1, y1 = min(image.width, t.x1 + TABLE_PAD), min(image.height, t.y1 + TABLE_PAD)
        crop = image.crop((x0, y0, x1, y1))

        results.append({
            "bbox": [round(v) for v in (t.x0, t.y0, t.x1, t.y1)],
            "score": round(t.score, 3),
            **_read_crop(crop, text_fn, (x0, y0)),
        })
    return results


def _runs(profile, min_gap: int) -> list[tuple[int, int]]:
    """Spans [start, end) where profile > 0, merging spans separated by < min_gap."""
    spans: list[list[int]] = []
    for i, v in enumerate(profile):
        if v <= 0:
            continue
        if spans and i - spans[-1][1] < min_gap:
            spans[-1][1] = i + 1
        else:
            spans.append([i, i + 1])
    return [(a, b) for a, b in spans]


def extract_lines_below(image: Image.Image, table_bbox: list[int],
                        max_height: int = 300, stop_gap: int = 60,
                        text_fn: TextFn | None = None) -> list[list[dict]]:
    """Read the text lines just under a table (Subtotal / Tax / Total block).

    TATR's table box usually ends at the last line item, so the totals that
    follow are outside it. We find text lines by ink projection (no extra
    model), split each line into segments at wide horizontal gaps (label vs.
    value), and TrOCR every segment.

    Returns [[{"text", "confidence", "x0", "box"}, ...], ...], one list per line, top to bottom.
    """
    import numpy as np

    image = _white_paper(image.convert("RGB"))
    x0 = max(0, table_bbox[0] - TABLE_PAD)
    y0 = min(image.height, table_bbox[3] + 4)
    x1 = image.width
    y1 = min(image.height, y0 + max_height)
    if y1 - y0 < 8:
        return []
    region = image.crop((x0, y0, x1, y1))
    ink = np.asarray(region.convert("L")) < 160          # True = dark pixel

    lines = []
    last_end = None
    for ly0, ly1 in _runs(ink.sum(axis=1), min_gap=4):
        if ly1 - ly0 < 6:                                 # rules / borders, not text
            continue
        if last_end is not None and ly0 - last_end > stop_gap:
            break                                         # reached the footer
        last_end = ly1
        segs = _runs(ink[ly0:ly1].sum(axis=0), min_gap=25)
        lines.append([(sx0, ly0, sx1, ly1) for sx0, sx1 in segs])

    if text_fn is not None:                               # digital PDF: exact text, no OCR
        return [[{"text": text_fn((x0 + a, y0 + b, x0 + c, y0 + d)) or "", "confidence": 1.0, "x0": x0 + a,
                  "box": [x0 + a, y0 + b, x0 + c, y0 + d]}
                 for a, b, c, d in line] for line in lines]

    if not lines:
        return []
    text_ink = _table_ink(region, statistics.median(line[0][3] - line[0][1] for line in lines))
    pictures = [_line_pictures(region.crop(box), text_ink[box[1]:box[3], box[0]:box[2]])
                for line in lines for box in line]
    results = iter(_ocr([p for ps in pictures for p in ps]))
    texts = iter([(" ".join(t for t, _ in read if t), min((c for _, c in read), default=1.0))
                  for read in ([next(results) for _ in ps] for ps in pictures)])
    out = []
    for line in lines:
        row = []
        for box in line:
            text, conf = next(texts)
            row.append({"text": text, "confidence": conf, "x0": x0 + box[0],
                        "box": [x0 + box[0], y0 + box[1], x0 + box[2], y0 + box[3]]})
        out.append(row)
    return out


def _print_table(i: int, t: dict) -> None:
    print(f"\nTable {i + 1}  bbox={t['bbox']}  score={t['score']}")
    widths = [max(len(row[c]) for row in t["cells"]) for c in range(len(t["cells"][0]))] if t["cells"] else []
    for row, conf in zip(t["cells"], t["confidence"]):
        line = " | ".join(f"{v:<{w}}" for v, w in zip(row, widths))
        low = [f"{v!r}={p}" for v, p in zip(row, conf) if p < 0.8]
        print(f"  {line}" + (f"   <- low confidence: {', '.join(low)}" if low else ""))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: python -m app.core.tatr_extractor <image> [<image> ...]")
    print(f"device: {DEVICE}")
    for path in sys.argv[1:]:
        print(f"\n=== {path}")
        img = Image.open(path)
        found = extract_tables(img)
        if not found:
            print("  no table detected")
        for i, t in enumerate(found):
            _print_table(i, t)
        if found:
            print("\n  Lines below the last table:")
            for line in extract_lines_below(img, found[-1]["bbox"]):
                print("   ", "  ||  ".join(f"{s['text']} ({s['confidence']})" for s in line))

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

import os
import re
import sys
from dataclasses import dataclass
from functools import lru_cache
from typing import Callable

os.environ.setdefault("USE_TF", "0")  # PyTorch only; skip TensorFlow if it's installed

import torch
from PIL import Image, ImageOps, ImageStat
from torchvision import transforms

DETECTION_MODEL = "microsoft/table-transformer-detection"
STRUCTURE_MODEL = "microsoft/table-structure-recognition-v1.1-all"
OCR_MODEL = "microsoft/trocr-base-printed"

DETECT_THRESHOLD = 0.7   # min score for a detected table
STRUCT_THRESHOLD = 0.5   # min score for a row / column
TABLE_PAD = 40           # px added around a detected table before structure recognition
BLANK_STD = 8.0          # pixel std-dev below which a cell is treated as empty
OCR_BATCH = 64           # max cell crops per TrOCR call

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
    ocr = VisionEncoderDecoderModel.from_pretrained(OCR_MODEL).to(DEVICE).eval()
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

def _text_ink(crop: Image.Image):
    """Boolean ink mask of a cell with ruled lines (borders, underlines) removed."""
    import numpy as np

    ink = np.asarray(crop.convert("L")) < 195
    if ink.size == 0:
        return ink
    rule_rows = ink.mean(axis=1) > 0.6           # a row that is mostly ink = a horizontal rule
    rule_cols = ink.mean(axis=0) > 0.8           # a column that is mostly ink = a vertical rule
    ink = ink.copy()
    ink[rule_rows, :] = False
    ink[:, rule_cols] = False
    return ink


def _is_blank(crop: Image.Image) -> bool:
    if ImageStat.Stat(crop.convert("L")).stddev[0] < BLANK_STD:
        return True
    return _text_ink(crop).sum() < 12              # only lines / specks, no text


def _tighten(crop: Image.Image, margin: int = 8) -> Image.Image:
    """Trim a cell to its text and add a white margin.

    TrOCR is trained on text lines; a wide cell that is mostly white space (or that
    includes a ruled line) makes it hallucinate words and drop decimal points.
    """
    import numpy as np

    ink = _text_ink(crop)
    ys, xs = np.nonzero(ink)
    if len(xs):
        crop = crop.crop((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1))
    return ImageOps.expand(crop, border=margin, fill="white")


def _ocr(crops: list[Image.Image]) -> list[tuple[str, float]]:
    """TrOCR a batch of cell crops -> [(text, confidence 0-1)]."""
    if len(crops) > OCR_BATCH:                 # big tables: bounded GPU memory per call
        return [r for i in range(0, len(crops), OCR_BATCH) for r in _ocr(crops[i:i + OCR_BATCH])]
    if not crops:
        return []
    _, _, proc, ocr = _models()
    pixel_values = proc(images=crops, return_tensors="pt").pixel_values.to(DEVICE)
    with torch.no_grad():
        gen = ocr.generate(
            pixel_values, max_new_tokens=32,
            output_scores=True, return_dict_in_generate=True,
        )
    texts = proc.batch_decode(gen.sequences, skip_special_tokens=True)

    # Confidence = geometric mean of the chosen tokens' probabilities.
    logp = torch.stack(gen.scores, dim=1).log_softmax(-1)          # (batch, steps, vocab)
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
      '... $15.120' / '1,590.013' -> '... $15,120' / '1,590,013'   (thousands comma read as a dot)
    """
    t = text.strip()
    digits = sum(ch.isdigit() for ch in t)
    letters = sum(ch.isalpha() for ch in t)
    if not digits or letters > max(2, digits // 2):
        return t                                                  # a text cell, e.g. "Level 1:"
    t = re.sub(r"^[Ss][:.;]?\s*(?=[(\d])", "$ ", t)
    t = re.sub(r"(?<=[\d,(])[lLIi|Oo]+|[lLIi|Oo]+(?=[\d,)])", lambda m: m.group().translate(_LOOKALIKE), t)
    return _THOUSANDS_RE.sub(lambda m: m.group().replace(".", ","), t)


def _split_lines(cell: Image.Image) -> list[Image.Image]:
    """A wrapped cell ('Net cash provided by / operating activities') -> one crop per text line.

    TrOCR reads a single line; a two-line crop comes back as garbage.
    """
    import numpy as np

    ink = _text_ink(cell)
    spans = [(a, b) for a, b in _runs(ink.sum(axis=1), min_gap=3) if b - a >= 5]
    if len(spans) <= 1:
        return [cell]
    return [cell.crop((0, max(0, a - 2), cell.width, min(cell.height, b + 2))) for a, b in spans]


TextFn = Callable[[tuple[float, float, float, float]], "str | None"]


def _read_crop(crop: Image.Image, text_fn: TextFn | None = None,
               offset: tuple[float, float] = (0, 0)) -> tuple[list[list[str]], list[list[float]]]:
    """Table crop -> (cells, confidence): structure recognition + the text of every cell.

    text_fn(box in page-image pixels) returns a digital PDF's own text for that box;
    offset is the crop's top-left corner in the page image. Without text_fn, cells are OCR'd.
    """
    _, struct, _, _ = _models()
    parts = _run_detr(struct, crop, _STRUCT_TF, STRUCT_THRESHOLD)
    rows = _dedupe([p for p in parts if p.label == "table row"], "y")
    cols = _dedupe([p for p in parts if p.label == "table column"], "x")

    # Cell = intersection of a row box and a column box.
    cell_crops, positions = [], []
    cells = [["" for _ in cols] for _ in rows]
    conf = [[1.0 for _ in cols] for _ in rows]
    ox, oy = offset
    for r, row in enumerate(rows):
        for c, col in enumerate(cols):
            box = (col.x0, row.y0, col.x1, row.y1)
            if box[2] - box[0] < 4 or box[3] - box[1] < 4:
                continue
            if text_fn is not None:
                # Digital PDF: the exact text is in the file, no OCR needed.
                cells[r][c] = text_fn((box[0] + ox, box[1] + oy, box[2] + ox, box[3] + oy)) or ""
                continue
            cell = crop.crop(box)
            if _is_blank(cell):
                continue
            for line in _split_lines(cell):
                if not _is_blank(line):
                    cell_crops.append(_tighten(line))
                    positions.append((r, c))

    # Lines of one cell are joined; the cell's confidence is its weakest line's.
    texts: dict[tuple[int, int], list[str]] = {}
    for (r, c), (text, p) in zip(positions, _ocr(cell_crops)):
        texts.setdefault((r, c), []).append(text)
        conf[r][c] = min(conf[r][c], p)
    for (r, c), parts in texts.items():
        cells[r][c] = clean_cell(" ".join(t for t in parts if t))
    return cells, conf


# ---------------------------------------------------------------- public API

def read_table(image: Image.Image) -> dict:
    """An image that is already just the table (e.g. FinTabNet crops): skip detection.

    Returns {"cells", "confidence"}, the same as one entry of extract_tables().
    """
    crop = ImageOps.expand(image.convert("RGB"), border=TABLE_PAD, fill="white")
    cells, conf = _read_crop(crop)
    return {"cells": cells, "confidence": conf}


def extract_tables(image: Image.Image, text_fn: TextFn | None = None) -> list[dict]:
    """Page image -> list of tables.

    text_fn: a digital PDF page's text lookup (document.Page.text_in); None = OCR.

    Each table: {
      "bbox": [x0, y0, x1, y1],          # in the page image
      "score": float,                    # table detection confidence
      "cells": [[str, ...], ...],        # rows x columns
      "confidence": [[float, ...], ...], # per cell: TrOCR confidence, 1.0 for PDF text / blank
      "source": "pdf-text" | "ocr",
    }
    """
    image = image.convert("RGB")
    det, struct, _, _ = _models()

    tables = [b for b in _run_detr(det, image, _DETECT_TF, DETECT_THRESHOLD) if b.label == "table"]
    results = []
    for t in sorted(tables, key=lambda b: b.y0):
        # Crop the table with padding, then find its rows and columns.
        x0, y0 = max(0, t.x0 - TABLE_PAD), max(0, t.y0 - TABLE_PAD)
        x1, y1 = min(image.width, t.x1 + TABLE_PAD), min(image.height, t.y1 + TABLE_PAD)
        crop = image.crop((x0, y0, x1, y1))
        cells, conf = _read_crop(crop, text_fn, (x0, y0))

        results.append({
            "bbox": [round(v) for v in (t.x0, t.y0, t.x1, t.y1)],
            "score": round(t.score, 3),
            "cells": cells,
            "confidence": conf,
            "source": "ocr" if text_fn is None else "pdf-text",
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

    Returns [[{"text", "confidence", "x0"}, ...], ...], one list per line, top to bottom.
    """
    import numpy as np

    image = image.convert("RGB")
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
        return [[{"text": text_fn((x0 + a, y0 + b, x0 + c, y0 + d)) or "", "confidence": 1.0, "x0": x0 + a}
                 for a, b, c, d in line] for line in lines]

    crops = [_tighten(region.crop(box)) for line in lines for box in line]
    texts = iter(_ocr(crops))
    out = []
    for line in lines:
        row = []
        for box in line:
            text, conf = next(texts)
            row.append({"text": text, "confidence": conf, "x0": x0 + box[0]})
        out.append(row)
    return out


def extract_tables_from_bytes(image_bytes: bytes) -> list[dict]:
    import io
    return extract_tables(Image.open(io.BytesIO(image_bytes)))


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

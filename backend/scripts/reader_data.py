"""Cut tables into pictures of one line of text each, with the right text: the data that trains the text reader.

  python -X utf8 scripts/reader_data.py TABLES.txt FOLDER OUT.zip [--per-table 40]

FOLDER is an extracted FinTabNet.c-Structure (images, words, and the .xml files in train, val or test).
The pictures are cut by the app's own code (tatr_extractor), so the reader trains on what it will be shown.
A line is kept only when it is certain which words are in the picture.
"""

from __future__ import annotations

import argparse
import io
import json
import random
import re
import statistics
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import tatr_extractor as tatr
from eval_fintabnet import _boxes

PAD = tatr.TABLE_PAD
PART_WIDTH = 0.8 * tatr.MAX_WIDTH      # a wide line is cut between words into parts of at most this many heights


def clean_label(words: list[str]) -> str:
    """The text as it should be read. The app removes leader dots from the picture, so they go here too."""
    t = " ".join(words).replace("…", "...").replace("\u00a0", " ").replace("\u00ad", "-")
    t = re.sub(r"(?:\s*\.){3,}", " ", t)
    t = re.sub(r"(?<=\()\s+|\s+(?=\))", "", t)                       # "(811 )" is printed as "(811)"
    return re.sub(r"\s+", " ", t).strip()


def _xml(folder: Path, table: str) -> Path:
    return next(p for s in ("train", "val", "test") if (p := folder / s / f"{table}.xml").exists())


def lines_of(folder: Path, table: str) -> list[tuple[Image.Image, str]]:
    boxes = _boxes(_xml(folder, table))
    rows, cols = boxes.get("table row", []), boxes.get("table column", [])
    if not rows or not cols:
        return []
    words = [(*(v + PAD for v in w["bbox"]), w["text"]) for w in
             json.loads((folder / "words" / f"{table}_words.json").read_text(encoding="utf-8")) if w["text"].strip()]
    crop = ImageOps.expand(Image.open(folder / "images" / f"{table}.jpg").convert("RGB"), border=PAD, fill="white")
    ink = tatr._table_ink(crop, statistics.median(r[3] - r[1] for r in rows))
    row_spans = [(r[1] + PAD, r[3] + PAD) for r in sorted(rows, key=lambda r: r[1])]
    out = []
    for col in cols:
        x0, x1 = max(0, int(col[0] + PAD)), min(crop.width, int(col[2] + PAD))
        if x1 - x0 < 4:
            continue
        for top, bottom in (line for lines in tatr._column_lines(ink[:, x0:x1], row_spans) for line in lines):
            height = bottom - top
            near = [(min(w[3], bottom) - max(w[1], top), w) for w in words if min(w[2], x1) - max(w[0], x0) > 0]
            here = sorted(w for shared, w in near if shared > 0.3 * height)
            if any(0.2 * height < shared <= 0.3 * height for shared, _ in near):
                continue                                             # part of another line is in the picture
            # Words cut by the column's edge, or lines of different rows that touch: not certain, so left out.
            if not here or any(w[0] < x0 - 2 or w[2] > x1 + 2 for w in here):
                continue
            middles = [(w[1] + w[3]) / 2 for w in here]
            if max(middles) - min(middles) > 0.3 * height or not all(top - 1 <= m <= bottom + 1 for m in middles):
                continue
            if height > 1.6 * statistics.median(w[3] - w[1] for w in here):
                continue
            parts: list[list[tuple]] = []
            for w in here:
                if re.fullmatch(r"[.…\s]+", w[4]):
                    continue
                if parts and w[2] - parts[-1][0][0] <= PART_WIDTH * height:
                    parts[-1].append(w)
                else:
                    parts.append([w])
            y0, y1 = max(0, top - 1), min(crop.height, bottom + 1)
            for i, part in enumerate(parts):
                a = x0 if i == 0 else int((parts[i - 1][-1][2] + part[0][0]) / 2)
                b = x1 if i == len(parts) - 1 else int((part[-1][2] + parts[i + 1][0][0]) / 2)
                text = clean_label([w[4] for w in part])
                if b - a < 2 or not text or len(text) > 60 or re.search(r"[\ue000-\uf8ff\ufffd\x00-\x1f]", text):
                    continue
                if ink[y0:y1, a:b].sum() < 12:
                    continue
                pictures = tatr._line_pictures(crop.crop((a, y0, b, y1)), ink[y0:y1, a:b])
                if len(pictures) == 1:
                    out.append((pictures[0], text))
    return out


def _work(folder: Path, per_table: int, table: str) -> list[tuple[bytes, str]]:
    found = lines_of(folder, table)
    if len(found) > per_table:
        found = random.Random(table).sample(found, per_table)          # a few huge tables should not dominate
    out = []
    for picture, text in found:
        data = io.BytesIO()
        picture.save(data, "PNG")
        out.append((data.getvalue(), text))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("tables", type=Path)
    ap.add_argument("folder", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--per-table", type=int, default=40)
    args = ap.parse_args()
    ids = args.tables.read_text(encoding="utf-8").split()
    labels = []
    with zipfile.ZipFile(args.out, "w") as z, ProcessPoolExecutor(6) as pool:
        for table, found in zip(ids, pool.map(partial(_work, args.folder, args.per_table), ids, chunksize=16)):
            for n, (data, text) in enumerate(found):
                name = f"{table}/{n}.png"
                z.writestr(name, data)
                labels.append([name, text])
        z.writestr("labels.json", json.dumps(labels, ensure_ascii=False))
    print(f"{len(ids)} tables, {len(labels)} lines, {args.out.stat().st_size / 1e6:.0f} MB")


def _self_check() -> None:
    assert clean_label(["Net", "income.", ".", ".", ".", "."]) == "Net income"
    assert clean_label(["$", "(811", ")"]) == "$ (811)"
    assert clean_label(["Inc.", "1.5"]) == "Inc. 1.5"


if __name__ == "__main__":
    _self_check()
    main()

"""Evaluate TabuLens on real FinTabNet.c test tables.

For every sampled table:
  1. Ground truth grid: words placed into the annotated row x column boxes.
  2. Prediction: TabuLens reads the image (TATR structure + TrOCR); the images
     are already table crops, so table detection is skipped.
  3. Extraction metrics: structure (row/col count), cell text, numbers.
  4. Reasoner on the GROUND TRUTH: how many real tables have checkable totals,
     and false alarms on correct published tables.
  5. Reasoner on the PREDICTION: does it flag tables TabuLens misread, and does
     it stay quiet on tables read correctly?
  6. Planted errors: typical OCR digit errors put into correct ground-truth
     tables -> detection rate and localisation.

Usage (from backend/):
    python scripts/eval_fintabnet.py --n 300                  # 300 dev tables
    python scripts/eval_fintabnet.py --n 0                    # all 1,000 dev tables
    python scripts/eval_fintabnet.py --n 300 --gt-only        # reasoner only, no GPU
    python scripts/eval_fintabnet.py --split heldout --n 0 --final   # ONCE, for the paper
    ... --exclude dev_ocr_300_v4      # only tables that run did not use
    ... --resume                      # continue a run that stopped, with the same arguments

Splits come from scripts/make_fintabnet_split.py: develop on dev only.
Writes results/<name>/tables.jsonl and summary.json at the project root.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
PROJECT = BACKEND.parents[1]
sys.path.insert(0, str(BACKEND))

from app.core import table_reasoner  # noqa: E402
from app.core.table_reasoner import _num  # noqa: E402

DEFAULT_DATA = PROJECT / "datasets" / "fintabnet" / "FinTabNet.c-Structure"
_DIGIT = re.compile(r"\d")


# ---------------------------------------------------------------- ground truth

def _boxes(xml_path: Path) -> dict[str, list[list[float]]]:
    out: dict[str, list[list[float]]] = {}
    for o in ET.parse(xml_path).getroot().iter("object"):
        b = o.find("bndbox")
        out.setdefault(o.find("name").text, []).append(
            [float(b.find(k).text) for k in ("xmin", "ymin", "xmax", "ymax")])
    return out


def _overlap(a0, a1, b0, b1) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _reading_order(words: list[dict]) -> str:
    """Join a cell's words line by line (top to bottom), left to right within a line.

    The PDF's own block/line numbers jumble wrapped labels, so lines are rebuilt
    from the word boxes: a word joins a line when its vertical centre is inside it.
    """
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (w["bbox"][1] + w["bbox"][3]) / 2):
        yc = (w["bbox"][1] + w["bbox"][3]) / 2
        if lines and lines[-1][0]["bbox"][1] <= yc <= lines[-1][0]["bbox"][3]:
            lines[-1].append(w)
        else:
            lines.append([w])
    return " ".join(w["text"] for line in lines for w in sorted(line, key=lambda w: w["bbox"][0]))


def load_gt(xml_path: Path, words_path: Path) -> dict:
    boxes = _boxes(xml_path)
    rows = sorted(boxes.get("table row", []), key=lambda b: b[1])
    cols = sorted(boxes.get("table column", []), key=lambda b: b[0])
    header = boxes.get("table column header", [])
    words = json.loads(words_path.read_text(encoding="utf-8"))

    slots = [[[] for _ in cols] for _ in rows]
    for w in words:
        x0, y0, x1, y1 = w["bbox"]
        r = max(range(len(rows)), key=lambda i: _overlap(y0, y1, rows[i][1], rows[i][3]), default=None)
        c = max(range(len(cols)), key=lambda i: _overlap(x0, x1, cols[i][0], cols[i][2]), default=None)
        if r is None or c is None:
            continue
        if _overlap(y0, y1, rows[r][1], rows[r][3]) <= 0 or _overlap(x0, x1, cols[c][0], cols[c][2]) <= 0:
            continue
        slots[r][c].append(w)

    cells = [[_reading_order(ws) for ws in row] for row in slots]
    header_rows = sum(
        1 for r in rows
        if any(_overlap(r[1], r[3], h[1], h[3]) > 0.5 * (r[3] - r[1]) for h in header))
    return {"cells": cells, "header_rows": header_rows}


# ---------------------------------------------------------------- comparison helpers

def _norm(text: str) -> str:
    """Compare text ignoring case, spaces, '$' and leader dots ('. . . .' vs '......')."""
    t = re.sub(r"(?:\.\s*){2,}|…", "", (text or "").lower())
    return re.sub(r"[\s$]", "", t)


def _cell_num(text: str):
    if not text or not _DIGIT.search(text):
        return None
    v = _num(text)
    return None if v is None else round(v, 2)


def _numbers(cells) -> Counter:
    return Counter(v for row in cells for t in row if (v := _cell_num(t)) is not None)


def compare(gt: list[list[str]], pred: list[list[str]]) -> dict:
    gt_n, pr_n = _numbers(gt), _numbers(pred)
    inter = sum((gt_n & pr_n).values())
    out = {
        "gt_shape": [len(gt), len(gt[0]) if gt else 0],
        "pred_shape": [len(pred), len(pred[0]) if pred else 0],
        "gt_numbers": sum(gt_n.values()),
        "numbers_found": inter,
        "pred_numbers": sum(pr_n.values()),
    }
    out["shape_match"] = out["gt_shape"] == out["pred_shape"]
    if out["shape_match"]:
        total = exact = num_total = num_exact = 0
        for gr, pr in zip(gt, pred):
            for g, p in zip(gr, pr):
                if not g.strip() and not p.strip():
                    continue
                total += 1
                exact += _norm(g) == _norm(p)
                gv = _cell_num(g)
                if gv is not None:
                    num_total += 1
                    num_exact += gv == _cell_num(p)
        out.update(cells=total, cells_exact=exact, num_cells=num_total, num_cells_exact=num_exact)
        out["extraction_ok"] = num_exact == num_total and num_total > 0
    else:
        out["extraction_ok"] = False
    return out


def amounts_by_check(gt: list[list[str]], pred: list[list[str]], gt_val: dict, pred_val: dict) -> dict:
    """Does a check on TabuLens's own output say anything about each single amount?

    -> {"passing" | "failed" | "none": [read correctly, total]}. Amounts are the numbers in
    the correct table's number columns, below the headings (not digits inside labels).
    "failed" means a check was reported there, even if another check there passes.
    Call it only when the two grids have the same shape, so that cells can be compared.
    """
    passing = covered_cells(pred_val)
    failed = {(i.get("row"), i.get("col")) for i in pred_val["issues"]}
    out = {"passing": [0, 0], "failed": [0, 0], "none": [0, 0]}
    layout = gt_val["layout"]
    for r, kind in layout["row_kinds"].items():
        r = int(r)
        for c in layout["numeric_cols"] if kind != "section" else []:
            true = _cell_num(gt[r][c]) if c < len(gt[r]) else None
            if true is None:
                continue
            group = out["failed" if (r, c) in failed else "passing" if (r, c) in passing else "none"]
            group[0] += true == _cell_num(pred[r][c])
            group[1] += 1
    return out


# ---------------------------------------------------------------- planted errors

def _mutate(text: str, rng: random.Random) -> str | None:
    """A typical OCR digit error: substitute, swap two adjacent digits, or drop one."""
    pos = [i for i, ch in enumerate(text) if ch.isdigit()]
    if len(pos) < 2:
        return None
    for _ in range(10):
        kind = rng.choice(["substitute", "swap", "drop"])
        t = list(text)
        if kind == "substitute":
            i = rng.choice(pos)
            t[i] = rng.choice([d for d in "0123456789" if d != t[i]])
        elif kind == "swap":
            pairs = [(a, b) for a, b in zip(pos, pos[1:]) if b == a + 1 and t[a] != t[b]]
            if not pairs:
                continue
            a, b = rng.choice(pairs)
            t[a], t[b] = t[b], t[a]
        else:
            del t[rng.choice(pos)]
        new = "".join(t)
        if _cell_num(new) is not None and abs(_cell_num(new) - _cell_num(text)) > 1.0:
            return new
    return None


def covered_cells(gt_val) -> set[tuple[int, int]]:
    """Cells protected by a passing check: each verified total and every input it adds."""
    out = set()
    for ch in gt_val["checks"]:
        if ch["ok"]:
            out.add((ch["row"], ch["col"]))
            out.update((i, ch["col"]) for i in ch.get("inputs", []))
    return out


def plant_errors(gt_cells, gt_val, rng: random.Random, k: int = 3) -> list[dict]:
    """Plant OCR-style digit errors into cells that a passing check covers.

    A number no check covers cannot be caught by arithmetic at all; that limit is
    reported separately as coverage, not mixed into the detection rate.
    """
    layout = gt_val["layout"]
    kinds = {int(r): kd for r, kd in layout["row_kinds"].items()}
    cand = sorted((r, c) for r, c in covered_cells(gt_val) if _cell_num(gt_cells[r][c]) is not None)
    results = []
    for r, c in rng.sample(cand, min(k, len(cand))):
        new = _mutate(gt_cells[r][c], rng)
        if new is None:
            continue
        cells = [list(row) for row in gt_cells]
        cells[r][c] = new
        v = table_reasoner.validate({"cells": cells})
        localised = any(
            i.get("col") == c and (i.get("row") == r or (kinds.get(i.get("row")) == "total" and i.get("row", -1) > r))
            for i in v["issues"])
        results.append({"row": r, "col": c, "row_kind": kinds[r], "from": gt_cells[r][c], "to": new,
                        "detected": v["status"] == "error", "localised": localised})
    return results


# ---------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=300)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--data", type=Path, default=DEFAULT_DATA)
    ap.add_argument("--name", default=None)
    ap.add_argument("--gt-only", action="store_true", help="skip the image pipeline")
    ap.add_argument("--split", choices=["dev", "heldout"], default="dev",
                    help="dev: for development. heldout: final paper numbers, run once")
    ap.add_argument("--final", action="store_true", help="required to touch the held-out split")
    ap.add_argument("--resume", action="store_true",
                    help="continue a run that stopped: keep its finished tables and do the rest")
    ap.add_argument("--exclude", default=None, metavar="NAME",
                    help="leave out the tables of an earlier run, results/NAME, to test on unseen ones")
    args = ap.parse_args()

    if args.split == "heldout" and not args.final:
        sys.exit("The held-out split is for the FINAL run only. Freeze the code, then pass --final.")
    split_file = args.data.parent / "splits" / f"{args.split}.txt"
    ids = [l.strip() for l in split_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.exclude:
        used = PROJECT / "results" / args.exclude / "tables.jsonl"
        seen = {json.loads(l)["id"] for l in used.read_text(encoding="utf-8").splitlines()}
        ids = [i for i in ids if i not in seen]
    xmls = [args.data / "test" / f"{i}.xml" for i in ids]
    sample = xmls if args.n <= 0 else random.Random(args.seed).sample(xmls, min(args.n, len(xmls)))
    out_dir = PROJECT / "results" / (args.name or f"fintabnet_{args.split}_{len(sample)}_seed{args.seed}")
    if (out_dir / "summary.json").exists() and (args.split == "heldout" or args.resume):
        sys.exit(f"{out_dir} has already finished.")
    if args.split == "heldout" and out_dir.exists() and not args.resume:
        sys.exit(f"{out_dir} exists: the held-out evaluation has already been started. Use --resume to continue it.")
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed + 1)

    # A run that stopped keeps the tables it finished. A half-written last line is dropped and redone.
    done: list[dict] = []
    results_file = out_dir / "tables.jsonl"
    if args.resume and results_file.exists():
        lines = results_file.read_text(encoding="utf-8").split("\n")
        done = [json.loads(l) for l in lines[:-1]]
        ids_done = [r["id"] for r in done]
        if ids_done != [x.stem for x in sample[:len(done)]]:
            sys.exit("The saved tables are not the start of this sample: were the arguments different?")
        results_file.write_text("".join(l + "\n" for l in lines[:-1]), encoding="utf-8")
        print(f"Continuing after {len(done)} finished tables.", flush=True)

    if not args.gt_only:
        from PIL import Image
        from app.core import tatr_extractor
        tatr_extractor._models()                                # load before timing

    records = []
    with open(results_file, "a" if done else "w", encoding="utf-8") as f:
        for i, xml in enumerate(sample, 1):
            tid = xml.stem
            gt = load_gt(xml, args.data / "words" / f"{tid}_words.json")
            gt_val = table_reasoner.validate({"cells": gt["cells"]})
            if i <= len(done):
                # Already finished. Its planted errors are made again only to keep the random
                # sequence the same, so a resumed run plants exactly what an unbroken one would.
                again = plant_errors(gt["cells"], gt_val, rng) if gt_val["status"] == "ok" and gt_val["checks"] else None
                if again != done[i - 1].get("plants"):
                    sys.exit(f"Table {tid} gives different planted errors from the saved run: the code has changed.")
                records.append(done[i - 1])
                continue
            numeric_cells = sum(_cell_num(t) is not None for row in gt["cells"][gt_val["layout"]["header_rows"]:]
                                for t in row)
            rec = {
                "id": tid,
                "numeric_cells": numeric_cells,
                "covered_cells": len(covered_cells(gt_val)) if gt_val["status"] == "ok" else 0,
                "gt_checks": len(gt_val["checks"]),
                "gt_status": gt_val["status"],
                "gt_issues": [x["message"] for x in gt_val["issues"]],
            }
            if gt_val["status"] == "ok" and gt_val["checks"]:
                rec["plants"] = plant_errors(gt["cells"], gt_val, rng)

            if not args.gt_only:
                img = Image.open(args.data / "images" / f"{tid}.jpg")
                t0 = time.perf_counter()
                pred = tatr_extractor.read_table(img)
                rec["seconds"] = round(time.perf_counter() - t0, 3)
                pred_val = table_reasoner.validate(pred)
                rec.update(compare(gt["cells"], pred["cells"]))
                rec["pred_checks"] = len(pred_val["checks"])
                rec["pred_status"] = pred_val["status"]
                rec["pred_issues"] = [x["message"] for x in pred_val["issues"]]
                if rec["shape_match"]:
                    rec["amounts"] = amounts_by_check(gt["cells"], pred["cells"], gt_val, pred_val)
                rec["pred_cells"] = pred["cells"]
            rec["gt_cells"] = gt["cells"]
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            records.append(rec)
            if i % 25 == 0 or i == len(sample):
                print(f"[{i}/{len(sample)}] done", flush=True)

    summary = {"split": args.split, **summarise(records, args.gt_only)}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print_summary(summary)
    print(f"\nResults: {out_dir}")


def _pct(a, b):
    return round(100 * a / b, 1) if b else None


def summarise(recs: list[dict], gt_only: bool) -> dict:
    n = len(recs)
    checkable = [r for r in recs if r["gt_checks"] > 0]
    gt_alarm = [r for r in checkable if r["gt_status"] == "error"]
    plants = [p for r in recs for p in r.get("plants", [])]
    s = {
        "tables": n,
        "reasoner_on_ground_truth": {
            "tables_with_checkable_totals": len(checkable),
            "pct_tables_with_checkable_totals": _pct(len(checkable), n),
            "checks_run": sum(r["gt_checks"] for r in recs),
            "false_alarm_tables": len(gt_alarm),
            "false_alarm_rate_pct": _pct(len(gt_alarm), len(checkable)),
            "numbers_covered_by_a_check_pct": _pct(sum(r.get("covered_cells", 0) for r in recs),
                                                   sum(r.get("numeric_cells", 0) for r in recs)),
        },
        "planted_errors": {
            "planted": len(plants),
            "detected": sum(p["detected"] for p in plants),
            "detection_rate_pct": _pct(sum(p["detected"] for p in plants), len(plants)),
            "localised_pct": _pct(sum(p["localised"] for p in plants), len(plants)),
            "detection_rate_detail_rows_pct": _pct(
                sum(p["detected"] for p in plants if p["row_kind"] == "detail"),
                sum(p["row_kind"] == "detail" for p in plants)),
            "detection_rate_total_rows_pct": _pct(
                sum(p["detected"] for p in plants if p["row_kind"] == "total"),
                sum(p["row_kind"] == "total" for p in plants)),
        },
    }
    if gt_only:
        return s

    same = [r for r in recs if r["shape_match"]]
    s["extraction"] = {
        "structure_exact_pct": _pct(len(same), n),
        "rows_exact_pct": _pct(sum(r["gt_shape"][0] == r["pred_shape"][0] for r in recs), n),
        "cols_exact_pct": _pct(sum(r["gt_shape"][1] == r["pred_shape"][1] for r in recs), n),
        "cell_text_exact_pct": _pct(sum(r["cells_exact"] for r in same), sum(r["cells"] for r in same)),
        "numeric_cell_exact_pct": _pct(sum(r["num_cells_exact"] for r in same), sum(r["num_cells"] for r in same)),
        "numbers_recall_pct": _pct(sum(r["numbers_found"] for r in recs), sum(r["gt_numbers"] for r in recs)),
        "numbers_precision_pct": _pct(sum(r["numbers_found"] for r in recs), sum(r["pred_numbers"] for r in recs)),
        "tables_fully_correct_pct": _pct(sum(r["extraction_ok"] for r in recs), n),
        "median_seconds": statistics.median(r["seconds"] for r in recs),
    }
    # Trust in one number. Only tables read with the right number of rows and columns can be compared.
    count = {k: [sum(r["amounts"][k][i] for r in same) for i in (0, 1)] for k in ("passing", "failed", "none")}
    right, total = (sum(v[i] for v in count.values()) for i in (0, 1))
    s["amounts_in_same_shape_tables"] = {
        "tables": len(same), "amounts": total, "correct_pct": _pct(right, total),
        "in_a_passing_check": count["passing"][1], "in_a_passing_check_correct_pct": _pct(*count["passing"]),
        "at_a_failed_check": count["failed"][1], "at_a_failed_check_correct_pct": _pct(*count["failed"]),
        "in_no_passing_check": count["none"][1], "in_no_passing_check_correct_pct": _pct(*count["none"]),
    }
    # Trust: only tables whose ground truth the reasoner can check and accepts.
    pool = [r for r in checkable if r["gt_status"] == "ok"]
    wrong = [r for r in pool if not r["extraction_ok"]]
    right = [r for r in pool if r["extraction_ok"]]
    verified = [r for r in pool if r["pred_status"] == "ok" and r["pred_checks"] > 0]
    s["reasoner_on_tabulens_output"] = {
        "pool_tables": len(pool),
        "misread_tables": len(wrong),
        "misread_flagged_pct": _pct(sum(r["pred_status"] == "error" for r in wrong), len(wrong)),
        "misread_unverifiable_pct": _pct(sum(r["pred_checks"] == 0 for r in wrong), len(wrong)),
        "correct_tables": len(right),
        "correct_wrongly_flagged_pct": _pct(sum(r["pred_status"] == "error" for r in right), len(right)),
        "base_rate_correct_pct": _pct(len(right), len(pool)),
        "verified_tables": len(verified),
        "correct_when_verified_pct": _pct(sum(r["extraction_ok"] for r in verified), len(verified)),
    }
    return s


def print_summary(s: dict) -> None:
    print("\n==================== SUMMARY ====================")
    print("(planted errors go only into numbers a passing check covers; see numbers_covered_by_a_check_pct)")
    for section, vals in s.items():
        if isinstance(vals, dict):
            print(f"\n{section}")
            for k, v in vals.items():
                print(f"  {k:<38} {v}")
        else:
            print(f"{section}: {vals}")


if __name__ == "__main__":
    main()

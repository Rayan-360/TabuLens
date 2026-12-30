"""How far can the sums found by table_reasoner._more_sums be trusted?

  python -X utf8 scripts/eval_sums.py                    practice (dev) tables
  python -X utf8 scripts/eval_sums.py --final LIST       tables held out for final testing: run ONCE, totals only,
                                                         and never use those tables for fixes

Luck: the same search on the same tables after each column's numbers are shuffled between rows. Almost no true sum
is left, so what still adds up is luck. Then every misread number of the saved practice readings is looked up: is it
inside a sum that passes (bad) or not?
"""

from __future__ import annotations

import copy
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core import table_reasoner as tr
from eval_fintabnet import DEFAULT_DATA, load_gt

RUNS = 5
READINGS = [Path(__file__).resolve().parents[3] / "results" / n / "tables.jsonl" for n in ("dev_ocr_300_v6", "dev_fresh_300_v6")]


def _cells(checks: list[dict]) -> set[tuple[int, int]]:
    return {(r, k["col"]) for k in checks if k["ok"] for r in [k["row"], *k.get("inputs", [])]}


def _split(cells: list[list[str]]) -> tuple[tr.Layout, list[dict], list[dict], list[dict]]:
    """layout, issues, the checks of the named rules, the extra sums."""
    layout, v = tr.analyse(cells), tr.validate({"cells": cells})
    more = tr._more_sums
    tr._more_sums = lambda *_: []
    try:
        named = tr.validate({"cells": cells})["checks"]
    finally:
        tr._more_sums = more
    return layout, v["issues"], named, v["checks"][len(named):]


def _shuffled(layout: tr.Layout, rng: random.Random) -> tr.Layout:
    fake = copy.deepcopy(layout)
    for c in fake.additive_cols:
        rows = [r for r in fake.rows if r.kind in ("detail", "total") and r.vals.get(c) is not None]
        values = [r.vals[c] for r in rows]
        rng.shuffle(values)
        for r, v in zip(rows, values):
            r.vals[c] = v
    return fake


def main() -> None:
    final = sys.argv[1:2] == ["--final"]
    ids = (Path(sys.argv[2]) if final else DEFAULT_DATA.parent / "splits" / "dev.txt").read_text(encoding="utf-8").split()
    amounts = before = after = found = luck = none = rescued = 0
    for n, t in enumerate(ids):
        cells = load_gt(DEFAULT_DATA / "test" / f"{t}.xml", DEFAULT_DATA / "words" / f"{t}_words.json")["cells"]
        layout, issues, named, extra = _split(cells)
        every = {(r.idx, c) for r in layout.rows if r.kind in ("detail", "total") for c in layout.additive_cols if r.vals.get(c) is not None}
        old, new = _cells(named) & every, _cells(named + extra) & every
        amounts, before, after = amounts + len(every), before + len(old), after + len(new)
        found += len({k["row"] for k in extra})
        none += not named
        rescued += not named and bool(extra)
        for run in range(RUNS):
            fake = _shuffled(layout, random.Random(n * RUNS + run))
            luck += len({k["row"] for k in tr._more_sums(fake, named, issues)}) / RUNS
    print(f"{len(ids)} tables: {before / amounts:.1%} of {amounts} amounts checked before, {after / amounts:.1%} with the extra sums")
    print(f"{found} extra sums, about {luck:.1f} by luck ({luck / max(found, 1):.1%}); {none} tables had no check, {rescued} of them have one now")

    if final:
        return

    right = wrong = missed = 0
    for path in READINGS:
        for line in path.open(encoding="utf-8"):
            x = json.loads(line)
            read, true = x.get("pred_cells"), x["gt_cells"]
            if not read or len(read) != len(true) or max(map(len, read)) != max(map(len, true)):
                continue
            layout, _, named, extra = _split(read)
            every = {(r.idx, c) for r in layout.rows if r.kind in ("detail", "total") for c in layout.additive_cols if r.vals.get(c) is not None}
            bad = {(r, c) for r, c in every if c >= len(true[r]) or tr._num(true[r][c]) != tr._num(read[r][c])}
            new = (_cells(extra) - _cells(named)) & every
            right, wrong, missed = right + len(new - bad), wrong + len(new & bad), missed + len(bad)
    print(f"as read from images: {right + wrong} more numbers checked, {right} of them read correctly; {missed} misread numbers in all")


if __name__ == "__main__":
    main()

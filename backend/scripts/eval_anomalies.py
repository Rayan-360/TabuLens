"""Measure anomaly detection on the FinTabNet DEV tables (reads dev.txt only, no GPU).

  1. Flags on correct published tables. These are not "wrong" (a real jump is still
     worth a look), but a reviewer has to read every one, so they must stay rare.
  2. One planted error per table, in a number of a year-by-year table, of two kinds:
       size slip  - a digit added or dropped (about 10 times too big or small)
       same size  - one digit changed, number of digits kept
     Caught = a NEW flag whose compared cells include the changed cell. Results are
     split by whether a math check already covers the number.

    cd backend
    python scripts/eval_anomalies.py [--show 15]
"""

from __future__ import annotations

import argparse
import json
import random
from collections import Counter

from eval_fintabnet import DEFAULT_DATA, PROJECT, _cell_num, covered_cells, load_gt  # also sets sys.path

from app.core import analytics, table_reasoner


def slip(text: str, kind: str, rng: random.Random) -> str | None:
    pos = [i for i, ch in enumerate(text) if ch.isdigit()]
    if len(pos) < 2:
        return None
    t = list(text)
    if kind == "size":
        i = rng.choice(pos)
        if rng.random() < 0.5:
            t.insert(i, rng.choice("123456789"))
        else:
            del t[i]
    else:
        i = rng.choice(pos)
        t[i] = rng.choice([d for d in "123456789" if d != t[i]])
    new = "".join(t)
    a, b = _cell_num(text), _cell_num(new)
    return new if a is not None and b is not None and a != b else None


def touches(a: dict, r: int, c: int) -> bool:
    return a["row"] == r and c in (a.get("col"), a.get("other_col"))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", type=int, default=0, help="print this many flags on correct tables")
    args = ap.parse_args()
    ids = (DEFAULT_DATA.parent / "splits" / "dev.txt").read_text(encoding="utf-8").split()
    rng = random.Random(7)

    tables = cells_seen = insights = with_insights = 0
    flagged_tables, kinds, samples = 0, Counter(), []
    planted, caught = Counter(), Counter()
    for tid in ids:
        gt = load_gt(DEFAULT_DATA / "test" / f"{tid}.xml", DEFAULT_DATA / "words" / f"{tid}_words.json")["cells"]
        table = {"kind": "generic", "cells": gt}
        layout = table_reasoner.analyse(gt)
        periods = analytics.period_columns(layout, gt)
        if not periods:
            continue
        tables += 1
        targets = [(r.idx, c) for r in layout.rows if r.kind in ("detail", "total")
                   for _, c in periods if r.vals.get(c)]
        cells_seen += len(targets)

        base = analytics.find_anomalies(table)
        flagged_tables += bool(base)
        kinds.update(a["kind"] for a in base)
        samples += [(tid, a["message"]) for a in base]
        ins = analytics.make_insights(table, "verified", base)
        insights += len(ins)
        with_insights += bool(ins)

        covered = covered_cells(table_reasoner.validate(table))
        for kind in ("size", "same"):
            for r, c in rng.sample(targets, min(5, len(targets))):   # first one that can be changed
                new = slip(gt[r][c], kind, rng)
                if new is None:
                    continue
                bad = [list(row) for row in gt]
                bad[r][c] = new
                before = [a for a in base if touches(a, r, c)]
                after = [a for a in analytics.find_anomalies({"kind": "generic", "cells": bad}) if touches(a, r, c)]
                where = "covered" if (r, c) in covered else "uncovered"
                planted[kind, where] += 1
                caught[kind, where] += bool(after) and not before
                break

    pct = lambda a, b: round(100 * a / b, 1) if b else None
    out = {
        "split": "dev", "tables": len(ids),
        "settings": {"JUMP": analytics.JUMP, "STEADY": analytics.STEADY, "MIN_SHARE": analytics.MIN_SHARE},
        "year_by_year_tables": tables, "numbers_compared": cells_seen,
        "correct_tables_with_a_flag": flagged_tables, "correct_tables_with_a_flag_pct": pct(flagged_tables, tables),
        "flags_on_correct_tables": sum(kinds.values()), "flags_by_kind": dict(kinds),
        "flags_per_100_numbers": pct(sum(kinds.values()), cells_seen),
        "tables_with_insights": with_insights, "insights": insights,
        "planted": {f"{k}_{w}": {"planted": planted[k, w], "caught": caught[k, w], "caught_pct": pct(caught[k, w], planted[k, w])}
                    for k in ("size", "same") for w in ("covered", "uncovered")},
    }
    path = PROJECT / "results" / "anomalies_dev"
    path.mkdir(parents=True, exist_ok=True)
    (path / "summary.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
    random.Random(1).shuffle(samples)
    for tid, msg in samples[:args.show]:
        print(f"  {tid[:26]:<26} {msg[:170]}")


if __name__ == "__main__":
    main()

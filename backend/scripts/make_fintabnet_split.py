"""Split the FinTabNet.c TEST tables into a dev set and a held-out test set.

  dev       - we may look at results and fix TabuLens on these, as often as needed
  heldout   - never inspected; evaluated ONCE at the end, for the paper's numbers

Every table already looked at during development goes into dev, so the held-out
set is truly unseen. The split is deterministic and written once; re-running the
script refuses to overwrite it.

    python scripts/make_fintabnet_split.py
writes datasets/fintabnet/splits/{dev,heldout}.txt (one table id per line).
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[3]
DATA = PROJECT / "datasets" / "fintabnet" / "FinTabNet.c-Structure"
SPLITS = PROJECT / "datasets" / "fintabnet" / "splits"
DEV_SIZE = 1000
SEED = 2026


def seen_during_development(xmls: list[Path]) -> set[str]:
    """Tables whose results were inspected before the split existed."""
    seen = {x.stem for x in random.Random(0).sample(xmls, 5)}      # smoke tests (seed 0, n=5)
    seen |= {x.stem for x in random.Random(0).sample(xmls, 300)}   # 300-table runs (seed 0)
    seen.add("ZBRA_2003_page_45_table_0")                           # sample viewed after download
    return seen


def main() -> None:
    if (SPLITS / "heldout.txt").exists():
        sys.exit(f"Split already exists in {SPLITS}; it must not change. Delete it only on purpose.")
    xmls = sorted((DATA / "test").glob("*.xml"))
    ids = [x.stem for x in xmls]
    seen = seen_during_development(xmls)
    assert seen <= set(ids), "a seen table is missing from the test folder"

    rest = sorted(set(ids) - seen)
    random.Random(SEED).shuffle(rest)
    fill = DEV_SIZE - len(seen)
    dev = sorted(seen | set(rest[:fill]))
    heldout = sorted(rest[fill:])
    assert not set(dev) & set(heldout) and len(dev) + len(heldout) == len(ids)

    SPLITS.mkdir(parents=True, exist_ok=True)
    (SPLITS / "dev.txt").write_text("\n".join(dev) + "\n", encoding="utf-8")
    (SPLITS / "heldout.txt").write_text("\n".join(heldout) + "\n", encoding="utf-8")
    print(f"total {len(ids)}  |  seen so far {len(seen)} (all in dev)")
    print(f"dev {len(dev)}  |  heldout {len(heldout)}  ->  {SPLITS}")


if __name__ == "__main__":
    main()

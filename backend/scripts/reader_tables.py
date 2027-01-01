"""Take training tables for the text reader out of FinTabNet.c-Structure.tar.gz, without unpacking all of it.

  python -X utf8 scripts/reader_tables.py ARCHIVE.tar.gz OUT --one-in 30

Writes OUT/images, words, train and val, and the lists OUT/train.txt and OUT/val.txt.
Every company of our own dev and held-out tables is left out, so the final test stays unseen.
Companies in the validation list are not in the training list.
"""

from __future__ import annotations

import argparse
import re
import tarfile
import zlib
from pathlib import Path

NAME = re.compile(r"(?:^|/)(train|val|test|images|words)/(([A-Z0-9.\-]+)_\d{4}_page_\d+_table_\d+)(_words\.json|\.xml|\.jpg)$")
OURS = Path(__file__).resolve().parent / "reader_test_companies.txt"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("archive", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--one-in", type=int, default=1, help="keep one table in this many")
    args = ap.parse_args()
    ours = set(OURS.read_text(encoding="utf-8").split())
    have: dict[str, set[str]] = {k: set() for k in ("train", "val", "images", "words")}
    skipped = set()
    for k in have:
        (args.out / k).mkdir(parents=True, exist_ok=True)
    with tarfile.open(args.archive, "r|gz") as tar:
        for member in tar:
            m = NAME.search(member.name)
            if not m or not member.isfile():
                continue
            kind, table, company, end = m.groups()
            if company in ours:
                skipped.add(company)
                continue
            if kind == "test" or zlib.crc32(table.encode()) % args.one_in:
                continue
            (args.out / kind / f"{table}{end}").write_bytes(tar.extractfile(member).read())
            have[kind].add(table)
    whole = have["images"] & have["words"]
    company_of = lambda t: re.sub(r"_\d{4}_page.*", "", t)
    val = {t for t in have["val"] & whole}
    train = {t for t in have["train"] & whole if company_of(t) not in {company_of(v) for v in val}}
    for name, tables in (("train", train), ("val", val)):
        (args.out / f"{name}.txt").write_text("\n".join(sorted(tables)), encoding="utf-8")
        print(f"{name}: {len(tables)} tables of {len({company_of(t) for t in tables})} companies")
    print(f"left out: {len(skipped)} companies of our own test tables, {len(have['train'] & whole) - len(train)} tables of validation companies")


if __name__ == "__main__":
    main()

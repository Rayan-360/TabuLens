"""Extract only the TEST split of FinTabNet.c from the downloaded archive.

The Table Transformer structure model we use was trained on FinTabNet.c's TRAIN
split, so evaluation must use the test split only.

Usage:
    python scripts/extract_fintabnet_test.py <archive.tar.gz> <out_dir> [--list]

Pass 1 reads the member list (and the test file list); pass 2 extracts the test
annotations, their images and their word files. Extraction uses tarfile's 'data'
filter, so no member can be written outside out_dir.
"""

from __future__ import annotations

import sys
import tarfile
from collections import Counter
from pathlib import Path, PurePosixPath


def main() -> None:
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    archive, out_dir = Path(sys.argv[1]), Path(sys.argv[2])
    list_only = "--list" in sys.argv

    # Pass 1: names only.
    names = []
    test_list_text = None
    with tarfile.open(archive, "r:gz") as tf:
        for m in tf:
            names.append(m.name)
            if m.isfile() and PurePosixPath(m.name).name.lower() in ("test_filelist.txt", "test.txt"):
                test_list_text = tf.extractfile(m).read().decode("utf-8", "replace")

    dirs = Counter(str(PurePosixPath(n).parent) for n in names)
    print(f"{len(names)} members. Top folders:")
    for d, n in dirs.most_common(15):
        print(f"  {n:>8}  {d}")
    if list_only:
        print("\nSample names:", *names[:10], sep="\n  ")
        return

    # Which annotation files belong to the test split?
    test_xml = [n for n in names if n.endswith(".xml") and "/test/" in f"/{n}"]
    if not test_xml and test_list_text:
        wanted = {PurePosixPath(l.strip()).name for l in test_list_text.splitlines() if l.strip()}
        test_xml = [n for n in names if PurePosixPath(n).name in wanted]
    stems = {PurePosixPath(n).stem for n in test_xml}
    print(f"\nTest annotations: {len(test_xml)}")
    if not stems:
        sys.exit("Could not identify the test split; run with --list and inspect the layout.")

    def wanted(name: str) -> bool:
        p = PurePosixPath(name)
        if name in test_xml or p.name.lower().startswith("test"):
            return True
        stem = p.stem.removesuffix("_words")
        return stem in stems and p.suffix.lower() in (".jpg", ".png", ".json")

    # Pass 2: extract the test files.
    out_dir.mkdir(parents=True, exist_ok=True)
    count = Counter()
    with tarfile.open(archive, "r:gz") as tf:
        for m in tf:
            if m.isfile() and wanted(m.name):
                tf.extract(m, out_dir, filter="data")
                count[PurePosixPath(m.name).suffix.lower()] += 1
    print("Extracted:", dict(count))


if __name__ == "__main__":
    main()

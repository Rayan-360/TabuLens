"""The final test of Ask. It can be run ONCE, on committed code.

    python scripts/final_test.py --sheet     # make the pages friends look at, and the file for their questions
    python scripts/final_test.py --check     # is everything ready? Asks none of the test questions
    python scripts/final_test.py --final     # the one run. Prints totals only

Ask gets correctly read tables, so this measures Ask and not the reading of pages. Each question
is asked with its own document chosen. Goal, set before the run: at least 90 in 100 right, and no
wrong number shown without a warning, and every number linked to its source. "Possible match" answers are counted apart.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime

from eval_fintabnet import BACKEND, DEFAULT_DATA, PROJECT, load_gt  # also sets sys.path
from final_questions import MADE_UP, REAL, SHEET

from app.core import ask, search
from app.core.table_reasoner import _num

FOLDER = PROJECT / "ask_final_test"
FRIENDS = FOLDER / "friends_questions.csv"
RESULT = PROJECT / "results" / "ask" / "final_test.json"
NOTHING = re.compile(r"\s*(not there|not in (it|the document)|none|no answer)\s*", re.I)


def cells_of(name: str) -> dict:
    return MADE_UP[name][0] if name in MADE_UP else {"kind": "generic", "cells": load_gt(
        DEFAULT_DATA / "test" / f"{name}.xml", DEFAULT_DATA / "words" / f"{name}_words.json")["cells"]}


def size(text) -> float | None:
    """The number in a printed value, without its sign: a cost may be printed as (5) or 5."""
    x = _num(re.sub(r"(\.\s*){2,}|[$%+\s]", "", str(text).lstrip(" .")))
    return None if x is None else abs(x)


def right_values(spec, cells) -> list[set]:
    """What has to be shown: one set of accepted values for each number asked for."""
    kind, *args = spec
    at = lambda rc: size(cells[rc[0]][rc[1]])
    signed = lambda rc: _num(re.sub(r"(\.\s*){2,}|[$%+\s]", "", cells[rc[0]][rc[1]].lstrip(" .")))
    if kind == "cells":
        return [{at(rc)} for rc in args[0]]
    if kind == "broad":
        return [{at(args[0])}]
    if kind == "change":
        new, old = map(signed, args)
        return [{abs((new - old) / old * 100), abs(new - old)}]
    if kind == "mean":
        return [{abs(sum(map(signed, args[0])) / len(args[0]))}]
    if kind == "times":
        return [{at(args[0]) / at(args[1])}]
    if kind == "share":
        return [{at(args[0]) / at(args[1]) * 100}]
    return [{size(x) if size(x) is not None else x.strip().lower()} for x in args[0].split(";")]


def main_values(r: dict) -> list[str]:
    if r["calculation"]:
        return [r["calculation"]["value"], *re.findall(r"by ([\d,.]+)", r["calculation"]["text"])]
    if r["brief"]:
        return [x for line in r["brief"]["lines"] for x in (line["value"], *re.findall(r"by ([\d,.]+)", line["text"]))]
    return [a["value"] for a in r["answers"]]


def close(shown: str, want) -> bool:
    if isinstance(want, str):
        return shown.strip().lower() == want
    x = size(shown)
    places = len(m[1]) if (m := re.search(r"\.(\d+)", shown)) else 0
    return x is not None and abs(x - want) <= 0.5 * 10 ** -places + 1e-6


def grade(r: dict, spec, cells) -> str:
    shown = main_values(r)
    sure = r["state"] == "answered"
    if spec is None:
        return "right" if not shown else "WRONG, sounded sure" if sure else "wrong, marked possible"
    if not shown:
        return "asked back" if r["choices"] else "not found"
    wanted = right_values(spec, cells)
    good = all(any(close(s, w) for s in shown for w in ways) for ways in wanted)
    if good and spec[0] in ("cells", "row") and not r["calculation"]:       # other years of the right row are fine, other rows are not
        row_of = lambda f: int(f["key"].split(":")[0])
        rows = {rc[0] for rc in spec[1]} if spec[0] == "cells" else \
            {row_of(f) for f in r["answers"] if any(close(f["value"], w) for ways in wanted for w in ways)}
        good = all(row_of(f) in rows for f in r["answers"])
    if good and spec[0] == "says" and not r["calculation"] and not r["brief"]:
        good = len(shown) == len(wanted)
    return ("right" if sure else "right, marked possible") if good else "WRONG, sounded sure" if sure else "wrong, marked possible"


def written() -> list[tuple[str, str, object, str]]:
    return [(d, q, spec, "real tables") for d, qs in REAL.items() for q, spec in qs] + \
        [(d, q, spec, "made-up documents") for d, (_, qs) in MADE_UP.items() for q, spec in qs]


def friends() -> list[tuple[str, str, object, str]]:
    if not FRIENDS.exists():
        return []
    with FRIENDS.open(encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if (r["question"] or "").strip()]
    out = []
    for n, r in enumerate(rows, 2):
        if not (r["page"] or "").strip().isdigit() or not 1 <= int(r["page"]) <= len(SHEET) or not (r["right answer"] or "").strip():
            sys.exit(f"{FRIENDS.name}, line {n}: the page must be 1 to {len(SHEET)}, and the right answer must be filled in.")
        page = SHEET[int(r["page"]) - 1]
        out.append((page, r["question"].strip(), None if NOTHING.fullmatch(r["right answer"]) else
                    ("row" if page in REAL else "says", r["right answer"]), "friends' questions"))
    return out


def check() -> None:
    """The questions point at real numbers, and the grading works. No test question is asked."""
    for d, q, spec, _ in written():
        if spec:
            table = cells_of(d)
            for ways in right_values(spec, table.get("cells")):
                assert None not in ways, (d, "a right answer points at an empty cell")
    # Every sum of the made-up documents is right.
    for name, (t, _) in MADE_UP.items():
        assert not search._table(name, t)["item"]["validation"]["issues"], name
    cells = [["", "2025", "2024"], ["Revenue", "120", "100"], ["Tax", "(30)", "20"]]
    fact = lambda k, v: {"key": k, "value": v}
    made = lambda state="answered", answers=(), calc=None, choices=(): {
        "state": state, "answers": list(answers), "calculation": calc, "brief": None, "choices": list(choices)}
    one, both = ("cells", [(2, 1)]), ("cells", [(1, 1), (2, 1)])
    grow = ("change", (1, 1), (1, 2))
    for got, want in [
        (grade(made(answers=[fact("2:1", "30")]), one, cells), "right"),
        (grade(made(answers=[fact("2:1", "(30)"), fact("2:2", "20")]), one, cells), "right"),
        (grade(made(answers=[fact("2:1", "(30)"), fact("1:1", "120")]), one, cells), "WRONG, sounded sure"),
        (grade(made(answers=[fact("1:1", "120")]), both, cells), "WRONG, sounded sure"),
        (grade(made("possible", [fact("1:1", "120")]), one, cells), "wrong, marked possible"),
        (grade(made(calc={"value": "+20.0%", "text": ""}), grow, cells), "right"),
        (grade(made(calc={"value": "+21.0%", "text": ""}), grow, cells), "WRONG, sounded sure"),
        (grade(made("not_found"), one, cells), "not found"), (grade(made("not_found", choices=[1]), one, cells), "asked back"),
        (grade(made(answers=[fact("1:1", "120"), fact("1:2", "100")]), ("row", "120"), cells), "right"),
        (grade(made(answers=[fact("1:1", "120"), fact("2:2", "20")]), ("row", "120"), cells), "WRONG, sounded sure"),
        (grade(made("not_found"), None, cells), "right"), (grade(made(answers=[fact("1:1", "120")]), None, cells), "WRONG, sounded sure"),
        (grade(made(answers=[fact("1:4", "1,050.60")]), ("says", "1050.6"), cells), "right"),
        (grade(made(calc={"value": "05 Apr 2026", "text": ""}), ("says", "05 Apr 2026"), cells), "right")]:
        assert got == want, (got, want)
    mine, theirs = written(), friends()
    print(f"ready: {len(mine)} written questions, {len(theirs)} from friends")


def final() -> None:
    if RESULT.exists():
        sys.exit("The final test has already been run. Its result is in results/ask/final_test.json.")
    repo = BACKEND.parent
    git = lambda *a: subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()
    if git("status", "--porcelain"):
        sys.exit("Commit the code first, so the result belongs to one exact version.")
    check()
    questions = written() + friends()
    if len(questions) < 100:
        sys.exit(f"Only {len(questions)} questions. The test needs 100.")
    ask.topic_ollama("warm up")                    # stops here when the model isn't running, before anything is used up
    tables, grades, details = {}, {}, []
    for d, q, spec, group in questions:
        tables.setdefault(d, [search._table(d, cells_of(d))])
        r = ask.answer(q, lambda: tables[d])
        if r["state"] == "model_unavailable":
            sys.exit("The AI model stopped answering. Nothing was saved; start it and run the test again.")
        g = grade(r, spec, cells_of(d).get("cells"))
        grades.setdefault(group, Counter())[g] += 1
        details.append({"group": group, "document": d, "question": q, "grade": g, "shown": main_values(r), "state": r["state"],
                        "no_source": bool(main_values(r)) and not r["answers"]})
    total = sum(grades.values(), Counter())
    n = len(questions)
    right = total["right"] + total["right, marked possible"]
    no_source = sum(d["no_source"] for d in details)
    out = {"when": datetime.now().isoformat(timespec="minutes"), "code": git("rev-parse", "HEAD"), "model": ask.model_name(), "questions": n,
           "right": right, "right_in_100": round(100 * right / n, 1), "without_a_source": no_source,
           "goal_met": right / n >= 0.9 and not total["WRONG, sounded sure"] and not no_source,
           "all": dict(total), "by_group": {k: dict(v) for k, v in grades.items()}, "details": details}
    RESULT.parent.mkdir(parents=True, exist_ok=True)
    RESULT.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "details"}, indent=1, ensure_ascii=False))


def sheet() -> None:
    """A PDF with five documents to look at, and an empty file for the questions."""
    from PIL import Image, ImageDraw, ImageFont
    Image.init()                                   # the PDF writer needs the JPEG plugin loaded
    font = lambda n, bold=False: ImageFont.truetype("arialbd.ttf" if bold else "arial.ttf", n)
    W, H = 1654, 1169
    titles = ["Company results", "Company profit, five years", "Invoice for building supplies", "Invoice for design work", "Bank statement"]
    first = Image.new("RGB", (W, H), "white")
    ImageDraw.Draw(first).multiline_text((110, 110), "Ask a question about each page", fill="black", font=font(52, True))
    ImageDraw.Draw(first).multiline_text((110, 230), "\n".join([
        "The next five pages are documents. For each one, write one or two questions", "that you would really want answered.", "",
        "Write the way you normally type. Short, long, or with mistakes is all fine.",
        "At least one question can be about something that is NOT on the page.", "",
        "For every question, send:", "   1.  the page number (1 to 5, printed at the top)", "   2.  your question",
        "   3.  the right answer from the page, or \"not there\"", "",
        "Example:   page 1  |  how much did they sell in 2017?  |  3,776.2"]), fill="black", font=font(32), spacing=18)
    pages = [first]
    for n, (name, title) in enumerate(zip(SHEET, titles), 1):
        t = cells_of(name)
        if t["kind"] == "invoice":
            money = lambda x: f"{x:,.2f}"
            rows = [["Description", "Quantity", "Unit price", "Amount"], *([i["description"], str(i["qty"]), money(i["unit_price"]), money(i["line_total"])] for i in t["line_items"]),
                    ["Subtotal", "", "", money(t["subtotal"])], *([e["label"], "", "", money(e["amount"])] for e in t["extras"]),
                    ["VAT" if name.startswith("building") else "Tax", "", "", money(t["tax"])], ["Total to pay", "", "", money(t["grand_total"])]]
        else:
            rows = [[re.sub(r"(\.\s*){2,}", "", c).strip() for c in r] for r in t["cells"]]
        page = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(page)
        d.text((110, 60), f"Page {n}: {title}", fill="black", font=font(40, True))
        step, f = min(56, 960 // len(rows)), font(26)
        cols = len(rows[0])
        wide = [max(d.textlength(r[c], font=f) for r in rows) + 50 for c in range(cols)]
        for i, r in enumerate(rows):
            y, x = 150 + i * step, 110
            for c, text in enumerate(r):
                left = c == 0 or name == "bank statement" and c == 1
                d.text((x, y) if left else (x + wide[c] - 20, y), text, fill="black", font=font(26, i == 0), anchor="la" if left else "ra")
                x += wide[c]
            d.line((110, y + step - 10, x, y + step - 10), fill="#cccccc")
        assert x < W, name
        pages.append(page)
    FOLDER.mkdir(exist_ok=True)
    pages[0].save(FOLDER / "documents_for_friends.pdf", save_all=True, append_images=pages[1:], resolution=140)
    if not FRIENDS.exists():                       # never overwrite collected questions
        FRIENDS.write_text("page,question,right answer\n", encoding="utf-8-sig")
    print("made", FOLDER)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    pick = ap.add_mutually_exclusive_group(required=True)
    for name in ("sheet", "check", "final"):
        pick.add_argument(f"--{name}", action="store_true")
    a = ap.parse_args()
    sheet() if a.sheet else check() if a.check else final()

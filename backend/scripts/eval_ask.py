"""Measure question answering: how often are the RIGHT saved numbers shown?

  1. Written questions about three small sample tables, worded the way people ask,
     including trick questions with no answer. TUNE may be used to improve the prompt;
     FINAL must not be. Both lists were written before any model answer was seen.
  2. Generated questions ("What was <row> in <year>?") about real FinTabNet DEV tables
     (dev.txt only), within the right document. Half ask for a row from another table,
     so the only right reply is "not found". Easier in wording than real questions.

Each is also scored with NO model (the top search result, after the year filter).
Needs Ollama running with the model.

    cd backend
    python scripts/eval_ask.py --set tune
    python scripts/eval_ask.py --set final --real 100
"""

from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import time
from collections import Counter
from difflib import SequenceMatcher

from eval_fintabnet import DEFAULT_DATA, PROJECT, load_gt  # also sets sys.path

from app.core import analytics, ask, search, table_reasoner

Y25, Y24, F25, F24 = "2025", "2024", "FY2025", "FY2024"
NONE: list = []

# (question, [(row label, column), ...])
TUNE = [
    ("How much did the company sell in 2025?", [("Revenue", F25)]),
    ("What was net profit in 2024?", [("Net profit", F24)]),
    ("How much tax did they pay in 2025?", [("Income tax", F25)]),
    ("What did goods cost to produce in 2025?", [("Cost of sales", F25)]),
    ("How much cash did the company have in 2025?", [("Cash and equivalents", Y25)]),
    ("Total assets for both years", [("Total assets", Y25), ("Total assets", Y24)]),
    ("What were current assets in total in 2024?", [("Total current assets", Y24)]),
    ("How much do customers owe the company in 2025?", [("Trade receivables", Y25)]),
    ("Compare inventories in 2024 and 2025", [("Inventories", Y25), ("Inventories", Y24)]),
    ("What is the long term debt in 2025?", [("Long-term borrowings", Y25)]),
    ("What is the unit price of the desk lamp?", [("Desk Lamp", "Unit price")]),
    ("How many office chairs were ordered?", [("Office Chair", "Quantity")]),
    ("What is the grand total of the invoice?", [("Grand total", "Amount")]),
    ("What was EBITDA in 2025?", NONE),
    ("How much profit per share in 2025?", NONE),
    ("What was profit before tax in 2025?", NONE),
    ("How much goodwill is there in 2025?", NONE),
    ("What dividends were paid in 2025?", NONE),
    ("What is the price of the bookshelf?", NONE),
    ("How many employees work there?", NONE),
]
FINAL = [
    ("What was turnover in 2024?", [("Revenue", F24)]),
    ("How much profit was left after tax in 2025?", [("Net profit", F25)]),
    ("What was the gross profit for 2024?", [("Gross profit", F24)]),
    ("How much was spent on administration in 2025?", [("Administrative expenses", F25)]),
    ("What did selling cost the company in 2024?", [("Selling expenses", F24)]),
    ("Operating profit in 2024 and 2025", [("Operating profit", F25), ("Operating profit", F24)]),
    ("What was the value of stock held at the end of 2025?", [("Inventories", Y25)]),
    ("What is the total equity in 2024?", [("Total equity", Y24)]),
    ("How much does the company owe its suppliers in 2025?", [("Trade payables", Y25)]),
    ("What are total liabilities in 2025, not counting equity?", [("Total liabilities", Y25)]),
    ("What was property, plant and equipment worth in 2024?", [("Property, plant and equipment", Y24)]),
    ("What is the subtotal on the invoice?", [("Subtotal", "Amount")]),
    ("How much in total was charged for the office chairs?", [("Office Chair", "Line total")]),
    ("What was depreciation in 2025?", NONE),
    ("What was interest expense in 2025?", NONE),
    ("How much was spent on research in 2025?", NONE),
    ("What was net cash from operating activities in 2025?", NONE),
    ("What were lease liabilities in 2025?", NONE),
    ("What was the discount on the invoice?", NONE),
    ("How many desks were ordered?", NONE),
]


def sample_tables() -> list[dict]:
    invoice = {"line_items": [
        {"description": "Office Chair", "qty": 6, "unit_price": 120.0, "line_total": 720.0},
        {"description": "Desk Lamp", "qty": 8, "unit_price": 22.5, "line_total": 180.0}],
        "subtotal": 900.0, "tax": 67.5, "grand_total": 967.5}
    return [search._table("annual_report.pdf", {"kind": "generic", "cells": table_reasoner._BALANCE_SHEET}, 0),
            search._table("annual_report.pdf", {"kind": "generic", "cells": table_reasoner._INCOME}, 1),
            search._table("furnishings_invoice.png", invoice)]


def _clean(label: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"(?:\s*\.){2,}", " ", label)).strip()


def real_questions(n: int) -> list[tuple[str, list, list[dict]]]:
    """[(question, right (label, column) pairs, tables)] from dev tables; half have no answer."""
    ids = (DEFAULT_DATA.parent / "splits" / "dev.txt").read_text(encoding="utf-8").split()
    rng = random.Random(11)
    rng.shuffle(ids)
    usable = []
    for tid in ids:
        cells = load_gt(DEFAULT_DATA / "test" / f"{tid}.xml", DEFAULT_DATA / "words" / f"{tid}_words.json")["cells"]
        layout = table_reasoner.analyse(cells)
        periods = analytics.period_columns(layout, cells)
        if not periods:
            continue
        table = search._table(f"{tid}.pdf", {"kind": "generic", "cells": cells})
        rows = search.rows_of([table])
        seen = Counter(_clean(r["label"]).lower() for r in rows)
        good = [r for r in rows if seen[_clean(r["label"]).lower()] == 1
                and 2 <= len(search._words(_clean(r["label"]))) <= 8]
        if good:
            usable.append((table, rows, good, {layout.col_names[c]: y for y, c in periods}))
        if len(usable) >= n + 1:
            break
    out = []
    for i, (table, rows, good, years) in enumerate(usable[:n]):
        have = [_clean(r["label"]).lower() for r in rows]
        columns = sorted(years)
        if i % 2 == 0:
            row = rng.choice(good)
            cols = [v["column"] for v in row["values"] if v["column"] in years]
            if cols:
                col = rng.choice(cols)
                out.append((f"What was {_clean(row['label'])} in {years[col]}?", [(row["label"], col)], [table]))
        else:
            # A row from another company's table that is not even similar to one here.
            other = [_clean(r["label"]) for r in usable[i + 1][2]]
            other = [o for o in other if max(SequenceMatcher(None, o.lower(), h).ratio() for h in have) < 0.6]
            if other:
                out.append((f"What was {rng.choice(other)} in {years[rng.choice(columns)]}?", NONE, [table]))
    return out


def top_result(question: str, options: list[dict]) -> list[int]:
    """The no-model baseline: every offered number of the best search row."""
    return [i for i, o in enumerate(options) if o["row"] is options[0]["row"]]


def grade(right: list, result: dict) -> str:
    got = {(a["label"], a["column"]) for a in result["answers"]}
    want = {(ask._short(label, 200), column) for label, column in right}
    if got == want:
        return "right" if want else "right: said not found"
    if not got:
        return "missed (said not found)"
    if got < want:
        return "incomplete"
    return "WRONG number shown"


def run(name: str, questions: list, show: bool) -> dict:
    """"Confirmed" = shown as the answer; "possible" = shown, but marked for checking."""
    out = {"questions": len(questions), "with_an_answer": sum(bool(r) for _, r, _ in questions)}
    for method, choose, confirm in (("AI", ask.ask_ollama, ask.confirm_ollama),
                                    ("top search result only", top_result, lambda q, row: True)):
        tiers = Counter()
        grades, times, wrong = Counter(), [], []
        answerable_right = none_right = 0
        for q, right, tables in questions:
            t0 = time.perf_counter()
            result = ask.answer(q, lambda: tables, choose, confirm)
            times.append(time.perf_counter() - t0)
            if result["state"] == "model_unavailable":
                grades["no usable reply"] += 1
                wrong.append((q, "no usable reply", result["message"]))
                continue
            g = grade(right, result)
            grades[g] += 1
            if result["answers"]:
                tiers["confirmed" if result["state"] == "answered" else "possible", g == "right"] += 1
            answerable_right += bool(right) and g == "right"
            none_right += not right and g.startswith("right")
            if not g.startswith("right"):
                wrong.append((q, g + " / " + result["state"], [(a["label"][:45], a["column"]) for a in result["answers"]][:4]))
        n_yes = out["with_an_answer"]
        out[method] = {"right_overall": f"{answerable_right + none_right}/{len(questions)}",
                       "right_when_there_is_an_answer": f"{answerable_right}/{n_yes}",
                       "right_when_there_is_none": f"{none_right}/{len(questions) - n_yes}",
                       "wrong_number_shown": f"{grades['WRONG number shown']}/{len(questions)}",
                       **{f"{t}_shown": f"{tiers[t, True]} right, {tiers[t, False]} not right" for t in ("confirmed", "possible")},
                       "grades": dict(grades), "median_seconds": round(statistics.median(times), 2)}
        if show and method == "AI":
            out["AI"]["mistakes"] = wrong
    print(f"\n===== {name}\n" + json.dumps(out, indent=2, ensure_ascii=False))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["tune", "final"], default="tune")
    ap.add_argument("--real", type=int, default=0, help="also ask about this many real dev tables")
    args = ap.parse_args()
    tables = sample_tables()
    written = [(q, right, tables) for q, right in (TUNE if args.set == "tune" else FINAL)]
    known = {(r["label"], v["column"]) for r in search.rows_of(tables) for v in r["values"]}
    for _, right, _ in written:
        assert set(right) <= known, right          # a typo here would count as a model mistake

    ask.ask_ollama("warm up", ask.choices("", search.rows_of(tables)[:1]))
    out = {"model": ask.model_name(), "written_" + args.set: run(f"written questions ({args.set})", written, args.set == "tune")}
    if args.real:
        out["real_dev_tables"] = run("real dev tables (generated questions)", real_questions(args.real), args.set == "tune")
    path = PROJECT / "results" / "ask"
    path.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"\W+", "_", ask.model_name())
    (path / f"{name}_{args.set}.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()

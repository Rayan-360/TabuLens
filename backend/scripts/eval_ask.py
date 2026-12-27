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
    python scripts/eval_ask.py --set calc-tune        (growth, margins, averages...)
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

from ask_questions import GUARD_FINAL, GUARD_TUNE, NATURAL_FINAL, NATURAL_TUNE
from record_questions import RECORD_FINAL, RECORD_TUNE, RECORD_UNSEEN, WORDING_TUNE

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


# Calculations: (question, the right result). None = there is nothing to calculate it from.
# Both lists were written before any model answer to them was seen.
CALC_TUNE = [
    ("How much did revenue grow in 2025?", "+13.8%"),
    ("By what percentage did net profit change from 2024 to 2025?", "+20.3%"),
    ("How much more did they sell in 2025 than in 2024?", "+13.8%"),
    ("What was the growth in total assets?", "+7.2%"),
    ("Did inventories go up in 2025?", "+8.1%"),
    ("What was the gross margin in 2025?", "41.1%"),
    ("What percentage of revenue was cost of sales in 2024?", "59.6%"),
    ("Current ratio in 2025", "1.95"),
    ("What is the average net profit?", "2,060"),
    ("Which year had the highest operating profit?", "2025"),
    ("Tax as a percentage of the subtotal on the invoice", "7.5%"),
    ("How much did revenue grow in 2024?", None),
    ("How much did EBITDA grow in 2025?", None),
    ("What percentage of revenue was spent on research in 2025?", None),
    ("How much did the number of employees change?", None),
]
CALC_FINAL = [
    ("How much did cost of sales rise in 2025?", "+12.3%"),
    ("What was the year on year change in operating profit?", "+20.5%"),
    ("By how much did income tax increase between 2024 and 2025?", "+21.0%"),
    ("Has total equity grown since 2024?", "+16.9%"),
    ("How did trade receivables change in 2025?", "+10.9%"),
    ("What was the net margin in 2024?", "17.2%"),
    ("What was the operating margin in 2025?", "24.2%"),
    ("What share of total assets was cash in 2025?", "8.1%"),
    ("Ratio of total liabilities to total equity in 2025", "0.82"),
    ("What were average selling expenses?", "1,125"),
    ("In which year was gross profit lowest?", "2024"),
    ("How much did depreciation change in 2025?", None),
    ("What is interest expense as a percentage of revenue in 2025?", None),
    ("How much did revenue change between 2021 and 2023?", None),
    ("What was the average share price?", None),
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


def removed_rows(final: bool) -> list[tuple[str, list, list[dict]]]:
    """Ask a real table for a row, before and after that row is taken out of it.

    Harder than asking for another company's row: the lines most like it are still there.
    A row that means the same as another row of its table would make this unfair, so only
    names that share no exact word set with another row are used.
    """
    ids = (DEFAULT_DATA.parent / "splits" / "dev.txt").read_text(encoding="utf-8").split()
    rng = random.Random(29)
    rng.shuffle(ids)
    ids, out = (ids[500:] if final else ids[:500]), []
    for tid in ids:
        cells = load_gt(DEFAULT_DATA / "test" / f"{tid}.xml", DEFAULT_DATA / "words" / f"{tid}_words.json")["cells"]
        layout = table_reasoner.analyse(cells)
        years = {layout.col_names[c]: y for y, c in analytics.period_columns(layout, cells)}
        rows = search.rows_of([search._table(f"{tid}.pdf", {"kind": "generic", "cells": cells})])
        words = Counter(frozenset(search._words(_clean(r["label"]))) for r in rows)
        good = [r for r in rows if words[frozenset(search._words(_clean(r["label"])))] == 1
                and 2 <= len(search._words(_clean(r["label"]))) <= 8 and any(v["column"] in years for v in r["values"])]
        if len(good) < 4:
            continue
        row = rng.choice(good)
        col = rng.choice([v["column"] for v in row["values"] if v["column"] in years])
        at = {int(v["key"].split(":")[0]) for v in row["values"]}
        less = search._table(f"{tid}.pdf", {"kind": "generic", "cells": [c for i, c in enumerate(cells) if i not in at]})
        q = f"What was {_clean(row['label'])} in {years[col]}?"
        out += [(q, [(row["label"], col)], [search._table(f"{tid}.pdf", {"kind": "generic", "cells": cells})]), (q, NONE, [less])]
        if len(out) >= (300 if final else 160):
            break
    return out


def run_records(name: str, questions: list, show: bool, extra: list[dict] = ()) -> dict:
    """extra: other saved documents, to see that they don't get in the way."""
    grades, mistakes, times = Counter(), [], []
    for i, (cells, q, want) in enumerate(questions):
        tables = [search._table("list.pdf", {"kind": "generic", "cells": cells}), *extra]
        t0 = time.perf_counter()
        r = ask.answer(q, lambda: tables)
        times.append(time.perf_counter() - t0)
        lines = r["brief"]["lines"] if r["brief"] else []
        got = (r["calculation"]["value"] if r["calculation"] else lines[0]["value"] if len(lines) == 1 else
               r["answers"][0]["value"] if len(r["answers"]) == 1 else "several" if r["answers"] else None)
        num = lambda x: abs(table_reasoner._num(x)) if x and table_reasoner._num(x) is not None else x
        ok = got is None if want is None else num(got) == num(want)
        kind = "right" if ok else "nothing found" if got is None else "WRONG shown"
        grades[("answer" if want else "no answer", kind if got is None or r["state"] != "possible" else kind + ", marked possible")] += 1
        if not ok:
            mistakes.append((q, "want " + str(want), "got " + str(got), r["state"], r["message"][:80]))
    n = sum(w is not None for *_, w in questions)
    count = lambda a: sum(v for (k, g), v in grades.items() if k == a and g.startswith("right"))
    out = {"right_when_there_is_an_answer": f"{count('answer')}/{n}", "right_when_there_is_none": f"{count('no answer')}/{len(questions) - n}",
           "grades": {" / ".join(k): v for k, v in grades.items()}, "median_seconds": round(statistics.median(times), 2)}
    if show:
        out["mistakes"] = mistakes
    print(f"\n===== {name}\n" + json.dumps(out, indent=1, ensure_ascii=False))
    return out


def run_guards(questions: list, tables: list[dict], show: bool) -> dict:
    good, total, mistakes = Counter(), Counter(), []
    for kind, q, allowed in questions:
        r = ask.answer(q, lambda: tables)
        got = {a["label"] for a in r["answers"]}
        said = r["message"] + (r["brief"]["note"] if r["brief"] else "")
        ok = {"normal": got == set(allowed), "advice": "advice" in said, "trick": got <= set(allowed)}.get(kind, not got)
        total[kind] += 1
        good[kind] += ok
        if not ok:
            mistakes.append((kind, q, r["state"], sorted(got)[:5], r["message"][:90]))
    out = {"right": f"{sum(good.values())}/{len(questions)}", **{k: f"{good[k]}/{total[k]}" for k in total}}
    if show:
        out["mistakes"] = mistakes
    print("\n===== guardrails\n" + json.dumps(out, indent=1, ensure_ascii=False))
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


def run_calculations(name: str, questions: list, tables: list[dict], show: bool) -> dict:
    right, wrong_shown, times, mistakes = Counter(), Counter(), [], []
    for q, want in questions:
        t0 = time.perf_counter()
        r = ask.answer(q, lambda: tables)
        times.append(time.perf_counter() - t0)
        lines = r["brief"]["lines"] if r["brief"] else []
        got = r["calculation"]["value"] if r["calculation"] else lines[0]["value"] if len(lines) == 1 else None
        right["with an answer" if want else "without one"] += got == want and (want is not None or not r["answers"])
        if got is not None and got != want:
            wrong_shown[r["state"]] += 1
        if got != want or (want is None and r["answers"]):
            mistakes.append((q, f"wanted {want}", f"got {got}", r["state"], r["message"],
                             [(a["label"], a["column"], a["value"]) for a in r["answers"]]))
    n = sum(w is not None for _, w in questions)
    out = {"questions": len(questions), "right_when_there_is_an_answer": f"{right['with an answer']}/{n}",
           "right_when_there_is_none": f"{right['without one']}/{len(questions) - n}",
           "wrong_results_shown": dict(wrong_shown), "median_seconds": round(statistics.median(times), 2)}
    if show:
        out["mistakes"] = mistakes
    print(f"\n===== {name}\n" + json.dumps(out, indent=2, ensure_ascii=False))
    return out


def run_natural(name: str, questions: list, tables: list[dict], show: bool) -> dict:
    grades, times, mistakes = Counter(), [], []
    for q, want, only in questions:
        turns = (q,) if isinstance(q, str) else q
        t0, previous = time.perf_counter(), ""
        for turn in turns:
            r = ask.answer(turn, lambda: tables, previous=previous)
            previous = r["question"]
        times.append(time.perf_counter() - t0)
        got = {a["label"] for a in r["answers"]}
        if want:
            g = "nothing found" if not got else "right" if set(want) <= got and (not only or got == set(want)) else "other numbers shown"
        else:
            g = "right: said not found" if not got else "number shown for a question without an answer"
        grades[g + ("" if r["state"] != "possible" else " (marked possible)")] += 1
        if not g.startswith("right"):
            mistakes.append((turns, g, r["state"], r["message"][:80], sorted(got)[:6]))
    n = sum(bool(w) for _, w, _ in questions)
    out = {"questions": len(questions), "right_when_there_is_an_answer": f"{sum(v for k, v in grades.items() if k in ('right', 'right (marked possible)'))}/{n}",
           "right_when_there_is_none": f"{grades['right: said not found']}/{len(questions) - n}",
           "grades": dict(grades), "median_seconds": round(statistics.median(times), 2)}
    if show:
        out["mistakes"] = mistakes
    print(f"\n===== {name}\n" + json.dumps(out, indent=1, ensure_ascii=False))
    return out


def save(which: str, out: dict) -> None:
    path = PROJECT / "results" / "ask"
    path.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"\W+", "_", ask.model_name())
    (path / f"{name}_{which}.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["tune", "final", "calc-tune", "calc-final", "natural-tune", "natural-final", "guard-tune", "guard-final", "record-tune", "record-final"], default="tune")
    ap.add_argument("--real", type=int, default=0, help="also ask about this many real dev tables")
    args = ap.parse_args()
    tables = sample_tables()
    if args.set.startswith("natural"):
        ask.topic_ollama("warm up")
        tune = args.set == "natural-tune"
        out = {"model": ask.model_name(), args.set: run_natural(args.set, NATURAL_TUNE if tune else NATURAL_FINAL, tables[:2], tune)}
        return save(args.set, out)
    if args.set.startswith("record"):
        ask.topic_ollama("warm up")
        out = {"model": ask.model_name()}
        if args.set == "record-tune":
            out["record-tune"] = run_records("lists, practice", RECORD_TUNE, True)
            out["wording"] = run_records("typos and short forms, practice", WORDING_TUNE, True)
            out["with_a_report_saved_too"] = run_records("lists, with a company report saved too", 
                [x for x in RECORD_TUNE if "net profit" not in x[1]], True, tables[:2])      # the report does answer that one
        else:
            out["record-final"] = run_records("lists, kept back", RECORD_FINAL, False)
            out["record-unseen"] = run_records("kinds of document without a guide", RECORD_UNSEEN, False)
        return save(args.set, out)
    if args.set.startswith("guard"):
        ask.topic_ollama("warm up")
        tune = args.set == "guard-tune"
        out = {"model": ask.model_name(), args.set: run_guards(GUARD_TUNE if tune else GUARD_FINAL, tables[:2], tune),
               "real_rows_kept_and_removed": run("real rows, kept and removed", removed_rows(not tune), tune)}
        return save(args.set, out)
    if args.set.startswith("calc"):
        ask.ask_ollama("warm up", ask.choices("", search.rows_of(tables)[:1]))
        tune = args.set == "calc-tune"
        out = {"model": ask.model_name(), args.set: run_calculations(
            args.set, CALC_TUNE if tune else CALC_FINAL, tables, tune)}
        return save(args.set, out)
    written = [(q, right, tables) for q, right in (TUNE if args.set == "tune" else FINAL)]
    known = {(r["label"], v["column"]) for r in search.rows_of(tables) for v in r["values"]}
    for _, right, _ in written:
        assert set(right) <= known, right          # a typo here would count as a model mistake

    ask.ask_ollama("warm up", ask.choices("", search.rows_of(tables)[:1]))
    out = {"model": ask.model_name(), "written_" + args.set: run(f"written questions ({args.set})", written, args.set == "tune")}
    if args.real:
        out["real_dev_tables"] = run("real dev tables (generated questions)", real_questions(args.real), args.set == "tune")
    save(args.set, out)


if __name__ == "__main__":
    main()

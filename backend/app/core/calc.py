"""Sums over saved numbers, shared by Ask and the analytics page.

Every result is worked out here from printed values, never by a model, and carries its
working and the numbers it used. It is `provisional` when one of those needs review.

A fact is what search.py records about one number: {"value", "status", "year", "unit", ...}.
Self-check:  python -m app.core.calc
"""

from __future__ import annotations

import re

from app.core.table_reasoner import _fmt, _num

# Costs are often printed in brackets: (7,300) is a cost of 7,300, so they are compared by size.
# A loss is not a cost: (50) to (100) in "Net profit" must never read as growth.
_COST = re.compile(r"\b(costs?|expens(e|es)|tax(es)?|depreciation|amorti[sz]ation|purchases)\b", re.I)
_NOT_COST = re.compile(r"\b(profit|income before|earnings|before|after|net of|benefit|credit|assets?)\b", re.I)
_BY_SIZE = "The table prints this cost in brackets, so its size is used."


def number(fact: dict) -> float | None:
    return _num(str(fact["value"]))


def _sizes(name: str, *values: float) -> bool:
    """Compare by size: a cost whose every number is printed as negative."""
    return all(v < 0 for v in values) and bool(_COST.search(name)) and not _NOT_COST.search(name)


def _result(op: str, value: str, text: str, formula: str, facts: list[dict], note: str = "") -> dict:
    units = {f.get("unit", "") for f in facts}
    if len(units) > 1:                             # one table prints its unit, another none or a different one
        note = (note + " The tables may not use the same unit (thousands, millions), so compare them first.").strip()
    return {"op": op, "value": value, "text": text, "formula": formula, "note": note,
            "provisional": any(f["status"] == "needs_review" for f in facts)}


def _clash(facts: list[dict]) -> bool:
    """Two different printed units: a sum over them would be meaningless."""
    return len({f.get("unit", "") for f in facts} - {""}) > 1


def change(name: str, old: dict, new: dict) -> dict | None:
    """From one year to a later one. No percentage of a loss or of zero: it would mislead."""
    a, b = number(old), number(new)
    if a is None or b is None or _clash([old, new]):
        return None
    span = f"from {old['year']} to {new['year']}"
    percent = ["%" in str(f["value"]) for f in (old, new)]
    if any(percent):
        if not all(percent):
            return None
        points = f"{abs(b - a):.2f}".rstrip("0").rstrip(".")
        verb = "didn’t change" if a == b else f"{'rose' if b > a else 'fell'} {points} percentage points"
        return _result("change", f"{'+' if b > a else '-' if b < a else ''}{points} points", f"{name} {verb} {span}.",
                       f"{_fmt(b)}% - {_fmt(a)}%", [old, new])
    if a == b:
        return _result("change", "0%" if a else "0", f"{name} didn’t change {span}.", f"{_fmt(b)} - {_fmt(a)}", [old, new])
    note = ""
    if _sizes(name, a, b):
        a, b, note = -a, -b, _BY_SIZE
    diff = _fmt(abs(b - a))
    if a > 0 and b >= 0:
        pct = (b - a) / a * 100
        return _result("change", f"{pct:+,.1f}%", f"{name} {'grew' if pct > 0 else 'fell'} by {diff} {span}.",
                       f"({_fmt(b)} - {_fmt(a)}) / {_fmt(a)}", [old, new], note)
    return _result("change", f"{'+' if b > a else '-'}{diff}", f"{name} went from {_fmt(a)} to {_fmt(b)} {span}.",
                   f"{_fmt(b)} - {_fmt(a)}", [old, new],
                   "No percentage is given, because a percentage of a negative number or of zero misleads.")


def ratio(top_name: str, bottom_name: str, top: dict, bottom: dict, as_times: bool = False) -> dict | None:
    a, b = number(top), number(bottom)
    if a is None or b is None or b <= 0 or _clash([top, bottom]) or any("%" in str(f["value"]) for f in (top, bottom)):
        return None
    note = ""
    if _sizes(top_name, a):
        a, note = -a, _BY_SIZE
    when = f" in {top['year']}" if top.get("year") else ""
    value = f"{a / b:.2f}" if as_times else f"{a / b * 100:.1f}%"
    text = f"{top_name} was {value}{' times' if as_times else ' of'} {bottom_name}{when}."
    return _result("ratio", value, text, f"{_fmt(a)} / {_fmt(b)}", [top, bottom], note)


def average(name: str, facts: list[dict]) -> dict | None:
    vals = [number(f) for f in facts]
    if len(vals) < 2 or None in vals or _clash(facts):
        return None
    note = ""
    if _sizes(name, *vals):
        vals, note = [-v for v in vals], _BY_SIZE
    pct = "%" if all("%" in str(f["value"]) for f in facts) else ""
    value = f"{_fmt(sum(vals) / len(vals))}{pct}"
    years = f"{facts[0]['year']} to {facts[-1]['year']}"
    return _result("average", value, f"{name} averaged {value} over {len(vals)} years, {years}.",
                   f"({' + '.join(_fmt(v) for v in vals)}) / {len(vals)}", facts, note)


def extreme(name: str, facts: list[dict], highest: bool) -> dict | None:
    vals = [number(f) for f in facts]
    if len(vals) < 2 or None in vals or _clash(facts):
        return None
    note = ""
    if _sizes(name, *vals):
        vals, note = [-v for v in vals], _BY_SIZE
    best = (max if highest else min)(vals)
    years = [str(f["year"]) for f, v in zip(facts, vals) if v == best]
    word = "highest" if highest else "lowest"
    shown = next(f["value"] for f, v in zip(facts, vals) if v == best)
    return _result("extreme", " and ".join(years), f"{name} was {word} in {' and '.join(years)}, at {shown}.",
                   f"{word} of {', '.join(_fmt(v) for v in vals)}", facts, note)


def across(name: str, facts: list[dict], highest: bool) -> dict | None:
    """The same line in several documents. Nothing says they share a currency or a unit."""
    vals = [number(f) for f in facts]
    if len(vals) < 2 or None in vals or _clash(facts):
        return None
    if _sizes(name, *vals):
        vals = [-v for v in vals]
    best = (max if highest else min)(vals)
    where = [f["document"] for f, v in zip(facts, vals) if v == best]
    years = {f.get("year") for f in facts}
    note = "Check that the documents use the same currency and unit."
    if len(years) > 1:
        note = "The years are different. " + note
    text = f"{name} is {'highest' if highest else 'lowest'} in {' and '.join(where)}, at {_fmt(best)}."
    return _result("documents", " and ".join(where), text, f"{'highest' if highest else 'lowest'} of {', '.join(_fmt(v) for v in vals)}", facts, note)


def _self_check() -> None:
    def f(value, year=None, status="checked", unit=""):
        return {"value": value, "year": year, "status": status, "unit": unit}

    r = change("Revenue", f("10,900", 2024), f("12,400", 2025))
    assert (r["value"], r["text"], r["formula"], r["provisional"]) == (
        "+13.8%", "Revenue grew by 1,500 from 2024 to 2025.", "(12,400 - 10,900) / 10,900", False), r
    assert change("X", f("200", 2024), f("150", 2025, "needs_review"))["provisional"]
    assert change("X", f("200", 2024), f("150", 2025))["value"] == "-25.0%"
    r = change("Profit", f("(50)", 2024), f("100", 2025))
    assert r["value"] == "+150" and "misleads" in r["note"], r
    assert change("X", f("0", 2024), f("5", 2025))["value"] == "+5"
    assert change("Margin", f("40.2%", 2024), f("41.7%", 2025))["value"] == "+1.5 points"
    assert change("X", f("40%", 2024), f("41", 2025)) is None
    assert change("X", f("5", 2024, unit="thousands"), f("5", 2025, unit="millions")) is None
    assert "same unit" in change("X", f("5", 2024, unit="thousands"), f("6", 2025))["note"]

    r = change("Cost of sales", f("(6,500)", 2024), f("(7,300)", 2025))
    assert r["value"] == "+12.3%" and "brackets" in r["note"], r
    assert change("Net profit", f("(50)", 2024), f("(100)", 2025))["value"] == "-50"
    assert ratio("Cost of sales", "revenue", f("(6,500)"), f("10,900"))["value"] == "59.6%"
    assert average("Net loss", [f("(50)", 2024), f("(100)", 2025)])["value"] == "-75"
    assert extreme("Cost of sales", [f("(5)", 2024), f("(9)", 2025)], True)["value"] == "2025"

    assert ratio("Tax", "revenue", f("45", 2025), f("900", 2025))["text"] == "Tax was 5.0% of revenue in 2025."
    assert ratio("A", "b", f("3"), f("2"), True)["value"] == "1.50"
    assert ratio("A", "b", f("3"), f("0")) is None and ratio("A", "b", f("3"), f("-2")) is None
    assert average("X", [f("10", 2023), f("20", 2024), f("33", 2025)])["value"] == "21"
    r = extreme("X", [f("10", 2023), f("33", 2024), f("20", 2025)], True)
    assert r["value"] == "2024" and extreme("X", [f("5", 2023), f("5", 2024), f("9", 2025)], False)["value"] == "2023 and 2024"
    print("calc self-check passed")


if __name__ == "__main__":
    _self_check()

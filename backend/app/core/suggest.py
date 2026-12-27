"""Suggest a correction when a check fails. A suggestion is never applied by itself.

For each failed check: try other ways the numbers in it could have been printed, the
way a reading mistake would change them, and keep a reading only if the WHOLE table
then checks better: that check passes, no other check breaks, and no check disappears.

Arithmetic says that a sum is wrong, not which number in it is wrong. Several readings
often repair the same sum, so `likely` is set only when one clearly stands out, and a
person always compares it with the source.

Run standalone to self-check:  python -m app.core.suggest
"""

from __future__ import annotations

import copy
import re

from app.core import reasoner, table_reasoner
from app.core.structurer import parse_number

MAX_LISTED = 3            # suggestions shown for one failed check
MAX_ISSUES = 12           # a table with more failed checks than this has a bigger problem
SURE = 0.85               # reading confidence under which a number is itself in doubt
# How big a mistake: right digits badly punctuated, a wrong digit, or only the sign.
FORMAT, DIGIT, SIGN = 1, 2, 3

_LETTERS = str.maketrans("BIlL|OoSsZzG", "811110055226")
_CORE = re.compile(r"[\dBIlL|OoSsZzG][\dBIlL|OoSsZzG.,: ]*")


def _write(digits: str, decimals: int, commas: bool) -> str | None:
    """'83472', 1 -> '8,347.2'. None when nobody would print it like that ('0,123')."""
    if decimals >= len(digits):
        digits = digits.rjust(decimals + 1, "0")
    whole, part = (digits[:-decimals], digits[-decimals:]) if decimals else (digits, "")
    if len(whole) > 1 and whole[0] == "0":
        return None
    whole = f"{int(whole):,}" if commas else whole
    return f"{whole}.{part}" if part else whole


def _readings(text: str, commas: bool) -> list[tuple[str, int]]:
    """Other ways to read this printed number -> [(text, kind of mistake)], likeliest kind first."""
    m = next((m for m in _CORE.finditer(text) if any(ch.isdigit() for ch in m.group())), None)
    if m is None or len(text) > 25:
        return []
    core = m.group().rstrip(" .,:")
    before, after = text[:m.start()].rstrip(" .:"), text[m.start() + len(core):].strip()
    before = f"{before} " if before.endswith("$") else before
    plain = core.translate(_LETTERS)
    digits = re.sub(r"\D", "", plain)
    tail = re.search(r"\.(\d+)$", plain)
    decimals = len(tail.group(1)) if tail else 0
    commas = commas or "," in text

    out: dict[str, int] = {}

    def add(body: str | None, kind: int, pre: str = before, post: str = after):
        if body is not None:
            out.setdefault(f"{pre}{body}{post}", kind)

    for d in dict.fromkeys((decimals, 0, 1, 2)):
        add(_write(digits, d, commas), FORMAT)
    same = _write(digits, decimals, commas)
    bare, rest = before.replace("(", "").replace("-", ""), after.replace(")", "")
    half = ("(" in text) != (")" in text)                               # one bracket was misread
    if half and "(" in text and digits.endswith("1") and len(digits) > 1:      # "(34.1)" read as "(34.11"
        add(_write(digits[:-1], max(0, decimals - 1), commas), FORMAT, f"{bare}(", f"){rest}")
        half = False
    if re.match(r"[58]\s+\d", core):                                     # "$ 369.5" read as "5 369.5"
        add(_write(digits[1:], decimals, commas), FORMAT, "$ ")
    if "(" in text or ")" in text or "-" in text:
        add(same, FORMAT if half else SIGN, bare, rest)
    add(same, FORMAT if half else SIGN, f"{bare}(", f"){rest}")

    n = len(digits)
    edits = [digits[:i] + d + digits[i + 1:] for i in range(n) for d in "0123456789"]
    edits += [digits[:i] + digits[i + 1] + digits[i] + digits[i + 2:] for i in range(n - 1)]
    edits += [digits[:i] + digits[i + 1:] for i in range(n) if n > 1]
    edits += [digits[:i] + d + digits[i:] for i in range(n + 1) for d in "0123456789"]
    for e in edits:
        add(_write(e, decimals, commas), DIGIT)
    out.pop(text, None)
    return list(out.items())


# ---------------------------------------------------------------- the two kinds of table

def _check(table: dict) -> dict:
    return (table_reasoner if table.get("kind") == "generic" else reasoner).validate(table)


def _failed(validation: dict) -> set:
    return {(i["location"], i["kind"]) for i in validation["issues"]}


def _passed(validation: dict) -> int:
    return sum(c["ok"] for c in validation.get("checks", []))


def _rule(validation: dict, issue: dict) -> str | None:
    """The rule checked at the place of this issue ('sum of the 3 rows above')."""
    return next((c["rule"] for c in validation.get("checks", [])
                 if (c["row"], c["col"]) == (issue.get("row"), issue.get("col"))), None)


def _involved(table: dict, issue: dict) -> list[str]:
    """Correction keys (see corrections.py) of the numbers the failed check used."""
    if table.get("kind") == "generic":
        return [f"{r}:{c}" for r, c in issue.get("cells", [])]
    if issue["kind"] == "line":
        i = re.search(r"\d+", issue["location"]).group()
        return [f"line:{i}:{f}" for f in ("qty", "unit_price", "line_total")]
    if issue["kind"] == "subtotal":
        return [f"line:{i}:line_total" for i in range(len(table["line_items"]))] + ["total:subtotal"]
    return ["total:subtotal", "total:tax", "total:grand_total"]


def _place(table: dict, key: str):
    """-> (container, index, reading confidence) of one number."""
    parts = key.split(":")
    if table.get("kind") == "generic":
        r, c = map(int, parts)
        try:
            conf = float(table["confidence"][r][c])
        except (KeyError, IndexError, TypeError):
            conf = 1.0
        return table["cells"][r], c, conf
    if parts[0] == "line":
        item = table["line_items"][int(parts[1])]
        return item, parts[2], (item.get("confidence") or {}).get(parts[2], 1.0)
    return table, parts[1], (table.get("totals_confidence") or {}).get(parts[1], 1.0)


def _shown(value) -> str:
    return value if isinstance(value, str) else "" if value is None else f"{value:.10g}"


# ---------------------------------------------------------------- public API

def suggest(table: dict, validation: dict) -> list[dict]:
    """-> [{"issue", "key", "from", "to", "likely"}], best first for each failed check.

    `issue` is the position of the failed check in validation["issues"].
    `key` and `to` can be sent to the corrections API as they are.
    """
    issues = validation.get("issues", [])
    if not issues or len(issues) > MAX_ISSUES:
        return []
    trial = copy.deepcopy(table)
    generic = table.get("kind") == "generic"
    failed, passed = _failed(validation), _passed(validation)
    out = []
    for n, issue in enumerate(issues):
        keys = _involved(table, issue)
        texts = {k: _shown(box[i]) for k in keys for box, i, _ in [_place(table, k)]}
        commas = generic and any("," in t for t in texts.values())
        gap = abs(issue["expected"] - issue["actual"])
        found = []
        for key in keys:
            box, i, conf = _place(trial, key)
            old, value = box[i], parse_number(texts[key])
            tried = set()
            for text, kind in _readings(texts[key], commas):
                new = parse_number(text)
                if new in tried:                          # '1,860' and '1,860.0' are one suggestion
                    continue
                if new is None or (kind == DIGIT and value is None) or (kind == FORMAT and new == value):
                    continue
                if kind == DIGIT and issue["kind"] != "line":
                    # A wrong digit moves the sum by exactly the gap, rounding aside. Cheap to
                    # rule out here, so the full check below runs only a few times.
                    unit = 10.0 ** -max(len(t.partition(".")[2].rstrip(")% ")) for t in (text, texts[keys[-1]]))
                    if abs(abs(new - value) - gap) > unit * (len(keys) + 1):
                        continue
                tried.add(new)
                box[i] = text if generic else new
                after = _check(trial)
                still = _failed(after)
                if (issue["location"], issue["kind"]) not in still and still <= failed and (
                        not generic or _passed(after) > passed):
                    found.append({"issue": n, "key": key, "from": texts[key], "to": text if generic else _shown(new),
                                  "_rank": (len(still), _rule(after, issue) != _rule(validation, issue), kind, conf >= SURE, conf)})
            box[i] = old
        found.sort(key=lambda f: f["_rank"])
        for j, f in enumerate(found[:MAX_LISTED]):
            # It stands out: it repairs more, keeps the rule the other columns follow, is a smaller mistake, or its number was hard to read.
            # Arithmetic alone never overrules a number that was read clearly: the check may be
            # the thing that is wrong. A misplaced dot is different, it is visible in the text.
            left, _, kind, clear, _ = f["_rank"]
            same_length = sum(map(str.isdigit, f["from"])) == sum(map(str.isdigit, f["to"]))
            only = len(found) == 1 and same_length
            plausible = kind == FORMAT or (kind == DIGIT and (not clear or only or len(failed) - left >= 2))
            f["likely"] = j == 0 and plausible and (len(found) == 1 or f["_rank"][:4] < found[1]["_rank"][:4])
            out.append(f)
    for f in out:
        del f["_rank"]
    return out


def _self_check() -> None:
    def table(cash="1,250", total="5,450", conf=1.0):
        return {"kind": "generic", "confidence": [[1, 1, 1], [1, conf, 1], [1, 1, 1], [1, 1, 1], [1, 1, 1]],
                "cells": [["", "2025", "2024"], ["Cash", cash, "980"], ["Receivables", "2,340", "2,110"],
                          ["Inventories", "1,860", "1,720"], ["Total current assets", total, "4,810"]]}

    def run(t):
        return suggest(t, _check(t))

    assert run(table()) == []                                             # nothing fails, nothing suggested
    for wrong in ("1.250", "$1.25.0", "12.50", "I,250"):       # right digits, badly read
        s = run(table(cash=wrong))
        assert s and s[0]["key"] == "1:1" and s[0]["likely"] and parse_number(s[0]["to"]) == 1250, (wrong, s)
    # 1,280 for 1,250: other numbers explain the same gap, so nothing is called likely...
    s = run(table(cash="1,280"))
    assert len(s) > 1 and not any(x["likely"] for x in s) and ("1:1", "1,250") in [(x["key"], x["to"]) for x in s], s
    # ...unless that number was also hard to read.
    s = run(table(cash="1,280", conf=0.6))
    assert s[0]["likely"] and (s[0]["key"], s[0]["to"]) == ("1:1", "1,250"), s
    # A sign alone is offered, but never called likely.
    s = run(table(cash="(1,250)"))
    assert s[0]["to"] == "1,250" and not s[0]["likely"], s
    t = table(cash="9,999")
    assert run(t) == [] and t["cells"][1][1] == "9,999"                   # no single misreading explains it

    inv = {"line_items": [{"qty": 2, "unit_price": 95.0, "line_total": 150.0, "confidence": {"unit_price": 0.5}},
                          {"qty": 1, "unit_price": 40.0, "line_total": 40.0}],
           "subtotal": 190.0, "tax": 10.0, "grand_total": 200.0}
    s = run(inv)
    assert s[0] == {"issue": 0, "key": "line:0:unit_price", "from": "95", "to": "75", "likely": True}, s
    print("suggest self-check passed")


if __name__ == "__main__":
    _self_check()

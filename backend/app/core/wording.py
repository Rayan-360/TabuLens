"""Tidy a question before anything else reads it: "waht was teh rev" -> "what was the revenue".

A word is only touched when it is neither in the saved tables nor a word Ask knows, and only
for the slips people make when typing. Another real word ("chain" for "chair") is left alone.
Self-check:  python -m app.core.wording
"""

from __future__ import annotations

import re

from app.core import brief, guard, plan, records, search

_SHORT = {
    "rev": "revenue", "revs": "revenue", "pat": "profit after tax", "pbt": "profit before tax", "np": "net profit", "gp": "gross profit",
    "cogs": "cost of goods sold", "opex": "operating expenses", "capex": "capital expenditure", "ppe": "property, plant and equipment",
    "eps": "earnings per share", "liab": "liabilities", "liabs": "liabilities", "bal": "balance", "qty": "quantity", "amt": "amount",
    "tot": "total", "avg": "average", "pct": "percentage", "yr": "year", "yrs": "years", "exp": "expenses", "inc": "income", "dep": "depreciation",
    "wat": "what", "wht": "what", "wot": "what", "pls": "please", "plz": "please", "u": "you", "r": "are",
}
# Words of questions that the other modules only have inside patterns, and common lines that must not be "corrected".
_MORE = """
average mean typical maximum minimum lowest cheapest cheaper dearest greatest earliest latest recent final current opening closing between before
after without including excluding above below under percentage percent ratio share margin difference increase decrease
balance deposit deposits withdrawal withdrawals payment payments salary salaries quantity price prices subtotal grand discount different altogether
january february march april june july august september october november december month week today yesterday
gross net operating assets inventory interest dividend dividends depreciation amortisation amortization goodwill provision capital expenditure
equipment property shipping freight delivery postage packing insurance rent rental lease leases wages staff travel advertising marketing repairs
electricity water internet phone fuel petrol food groceries restaurant invoice receipt vendor supplier customer number tax taxes
funds supplies status form pre peer two three four five six seven eight nine ten
""".split()
KNOWN = frozenset(_MORE) | guard._GENERAL | search._STOP | plan._EDGE | records._PLAIN | brief._FILLER | {
    w for s in [*brief._PHRASES, *search._SYNONYMS] for w in s}


def _slip(typed: str, word: str) -> int:
    """Is `typed` what comes out when someone means `word` and slips once? 0 = no, else 3 (likeliest) to 1."""
    a, b, n = typed, word, len(typed)
    if a == b:
        return 0
    at = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(n, len(b)))
    if n == len(b):
        x, y = a[at], b[at]
        if a[at + 1:at + 2] == y and b[at + 1:at + 2] == x and a[at + 2:] == b[at + 2:]:
            return 3 * (n >= 4 or n == 3 and at > 0)              # two letters swapped
        if at == 0 or a[at + 1:] != b[at + 1:]:
            return 0
        return n >= 5 and (x in "aeiou" and y in "aeiou" or {x, y} == {"l", "i"}) or n >= 8      # l and i: misread in a scan
    if at == 0:
        return 0
    if n + 1 == len(b) and a[at:] == b[at + 1:]:                  # a letter left out
        return 2 * (n >= 6 or n >= 4 and (b[at] in "aeiou" or b[at] == a[at - 1]))
    if n == len(b) + 1 and a[at + 1:] == b[at:]:                  # a letter too many
        return len(b) > 2 and (a[at] == a[at - 1] or n >= 6 and at < len(b))      # "leased" is not a slip for "lease"
    return 0


def _in_tables(tables: list[dict]) -> set[str]:
    out = set()
    for t in tables:
        x = t["item"]["table"]
        texts = [c for row in x["cells"] for c in row] if x.get("kind") == "generic" else \
            [r["label"] for r in search.rows_of([t])]
        out |= {w for text in (*texts, t["document"]) for w in search._words(text)}
    return out


def tidy(question: str, load) -> tuple[str, list[tuple[str, str]]]:
    """-> (the question with slips and short forms put right, [(typed, read as)] for words only the tables have)"""
    typed = {w for w in search._words(re.sub(r"\br ?& ?d\b", " ", question, flags=re.I)) if not w.isdigit()}
    if not typed - KNOWN and not re.search(r"\bfy", question, re.I):
        return question, []
    here = _in_tables(load())
    have = here | KNOWN
    fixed, guessed = {}, []
    for w in typed - have:
        if w in _SHORT:
            fixed[w] = _SHORT[w]
        elif re.fullmatch(r"fy\d\d", w):
            fixed[w] = f"FY20{w[2:]}"
        elif w.isalpha() and len(w) > 2 and not any(records._same_word(w, h) for h in have):
            words = {h: h for h in have if h.isalpha()} | {h + "s": h for h in here if h.isalpha() and not h.endswith("s")}
            near = {x: s for x in words if (s := _slip(w, x))}
            best = {x for x, s in near.items() if s == max(near.values())}
            if len(best) == 1:                     # two words are as close: leave it, don't guess
                fixed[w] = best.pop()
                if fixed[w] not in KNOWN:
                    guessed.append((w, fixed[w]))
    if not fixed:
        return question, []
    return re.sub(r"[^\W_]+", lambda m: fixed.get(m[0].lower(), m[0]), question), guessed


def _self_check() -> None:
    tables = [search._table("order.pdf", {"kind": "generic", "cells": [
        ["Item", "Quantity", "Price"], ["Office chair", "6", "120"], ["Desk lamp", "8", "22"], ["Stapler", "3", "16"], ["Brake cabies", "1", "100"]]})]
    fix = lambda q: tidy(q, lambda: tables)[0]
    for q, want in {"waht was teh revenu": "what was the revenue", "rev FY25": "revenue FY2025", "PAT 2025?": "profit after tax 2025?",
                    "hwo many offcie chairs": "how many office chairs", "price of a desk lmap": "price of a desk lamp", "qty of staplrs": "quantity of staplers",
                    "expences": "expenses", "the cheepest": "the cheapest", "brake cables": "brake cabies", "taxx": "tax",
                    "most expensve": "most expensive", "gros": "gross", "totl": "total"}.items():
        assert fix(q) == want, (q, fix(q))
    # Other real words, and words nobody knows, stay as they are.
    for q in ("the desk chain", "desk maps", "stables", "the lease", "socks", "shipping", "What was EBITDA?", "printer", "leased", "off", "jones", "lamps in 2024", "Tesla"):
        assert fix(q) == q, (q, fix(q))
    assert not _slip("gas", "gas")
    assert tidy("how many staplrs", lambda: tables)[1] == [("staplrs", "staplers")] and tidy("waht revenu", lambda: tables)[1] == []
    named = [search._table("r.pdf", {"kind": "generic", "cells": [["", "FY25"], ["PAT", "5"], ["Rev", "9"]]})]
    assert tidy("rev and PAT FY25", lambda: named)[0] == "rev and PAT FY25"          # printed like that: nothing to expand
    print("wording self-check passed")


if __name__ == "__main__":
    _self_check()

"""Split "revenue and net profit in 2025" into two questions, and turn "the last 3 years" into years.

Each part is then asked on its own (see ask.answer), so nothing here decides a number.
Self-check:  python -m app.core.parts
"""

from __future__ import annotations

import re

from app.core import guard, plan, search

MAX_PARTS = 6
_NUMBERS = {w: i for i, w in enumerate("two three four five six seven eight nine ten".split(), 2)}
_LAST_YEARS = re.compile(rf"\b((over|in|for|during|from|across|of) )?(the )?(last|past|previous|recent|latest) (\d{{1,2}}|{'|'.join(_NUMBERS)}) (financial |fiscal )?years\b", re.I)

_AND = r"(?:\s*,\s*(?:and\s+)?|\s+(?:and|as well as)\s+|\s+&\s+)"
# These name one thing, whatever the tables call it. "Between 1 and 10 March" is one period.
_ONE_THING = re.compile(
    r"\bbetween\b.+?\band\b\s*\S+|\bboth\b.+?\band\b(?= loss)|\bprofits? (and|&) loss(es)?\b|\bresearch (and|&) development\b|\bplant,? (and|&) equipment\b|"
    r"\bcash (and|&) (cash )?equivalents\b|\bgeneral,? (and|&) administrative\b|\bgoods (and|&) services\b|"
    r"\d(st|nd|rd|th)?\s*(,|and|&|to)\s*(?=\d)|\bup (and|&) down\b", re.I)
_CLAUSE = re.compile(r"^(what|whats|how|who|when|which|where|why|did|does|do|is|are|was|were)\b", re.I)
_BEFORE = plan._EDGE | frozenset("i you spend spent pay paid buy bought get got order ordered compare list price prices quantity number "
                                 "unit growth average highest lowest money both see change".split())
_AFTER = frozenset("grow grew change changed increase increased decrease decreased rise fall improve compare i you we they did do does was were is are be "
                   "cost buy bought order ordered charge charged have has year years last each in on for from to the of".split())
_SHARED = frozenset("opening closing gross net operating current non-current noncurrent short-term long-term "
                    "biggest smallest largest highest lowest cheapest maximum minimum average first last latest".split())
_FIELDS = frozenset("price prices cost quantity amount number total".split())


def last_years(question: str, tables: list[dict]) -> tuple[str, str]:
    """("average profit over the last 3 years") -> ("average profit in 2023, 2024 and 2025", what to say if there are fewer)"""
    m = _LAST_YEARS.search(question)
    if not m:
        return question, ""
    rows = search.search(question[:m.start()] + question[m.end():], tables, 1) or search.rows_of(tables)
    have = sorted({v["year"] for r in rows for v in r["values"] if v["year"]})
    n = _NUMBERS.get(m[5].lower()) or int(m[5])
    years = [str(y) for y in have if y > have[-1] - n] if have else []
    if not years:
        return question, ""
    text = f"in {', '.join(years[:-1])} and {years[-1]}" if len(years) > 1 else f"in {years[0]}"
    note = f"The tables have {len(years)} of those {n} years." if len(years) < n else ""
    return (question[:m.start()] + text + question[m.end():]).strip(), note


def split(question: str, tables: list[dict]) -> list[tuple[str, str]]:
    """-> [(what this part is about, the part as a question of its own)], or [] when it is one question"""
    if not re.search(_AND, question, re.I):
        return []
    p = plan.plan(question)
    if guard.asks_advice(question) or plan.asks_future(question) or p and p.op in ("ratio", "documents"):
        return []
    # Names with "and" or a comma in them are kept whole.
    hidden: list[str] = []

    def hide(m: re.Match) -> str:
        hidden.append(m[0])
        return f"\x00{len(hidden) - 1}\x00"
    q = question.strip().rstrip("?.! ")
    names = {c.strip() for t in tables for row in t["item"]["table"].get("cells", []) for c in row} | {r["label"] for r in search.rows_of(tables)}
    for name in sorted((n for n in names if re.search(r"\band\b|,|&", n, re.I) and 1 < len(search._words(n)) < 12), key=len, reverse=True):
        words = [w for w in search._words(name) if w != "and"]
        q = re.sub(r"\b" + r"(?:\W+(?:and\W+)?)".join(map(re.escape, words)) + r"\b", hide, q, flags=re.I) if len(words) > 1 else q
    q = _ONE_THING.sub(hide, q)

    def show(text: str) -> str:
        while "\x00" in text:
            text = re.sub("\x00(\\d+)\x00", lambda m: hidden[int(m[1])], text)
        return re.sub(r"\s+", " ", text).strip()

    if not re.search(r"\b(and|as well as)\b|&", q, re.I):          # "Discontinued operations, net of tax" is one line
        return []
    pieces = [x for x in re.split(_AND, q, flags=re.I) if x.strip()]
    if not 2 <= len(pieces) <= MAX_PARTS:
        return []
    years = plan._YEAR.findall(show(q))
    if all(_CLAUSE.match(x) for x in pieces[1:]):                 # two whole questions
        first = plan.item_in(show(pieces[0]))
        out = [show(pieces[0])]
        for x in map(show, pieces[1:]):
            x = re.sub(r"\b(it|that|they)\b", first, x, count=1, flags=re.I) if first else x
            out.append(x if plan._YEAR.search(x) or not years else f"{x} in {years[0]}")
        return [(plan.item_in(x), f"{x}?") for x in out]
    if any(_CLAUSE.match(x) for x in pieces[1:]) or re.search(r"\b(up|down)$", pieces[0].strip(), re.I):
        return []

    # One question about several things: what stands before the first and after the last belongs to all.
    head, tail = pieces[0].split(), pieces[-1].split()
    n = 0
    while n < len(head) - 1 and head[n].lower() in _BEFORE:
        n += 1
    k = len(tail)
    while k > 1 and (tail[k - 1].lower() in _AFTER or re.search(r"\d{4}", show(tail[k - 1]))):
        k -= 1
    before, after = head[:n], tail[k:]
    things = [head[n:], *(x.split() for x in pieces[1:-1]), tail[:k]]
    if len(things[0]) == 1 and things[0][0].lower() in _SHARED and len(things[-1]) > 1 and things[-1][0].lower() in _SHARED:
        things[:-1] = [[x[0], *things[-1][1:]] for x in things[:-1]]      # "gross and net profit"
    if len(things[-1]) > 2 and things[-1][1].lower() == "of" and all(x and x[0].lower() in _FIELDS for x in things):
        things[:-1] = [x if len(x) > 1 else [*x, *things[-1][1:]] for x in things[:-1]]      # "price and quantity of the lamp"
    if not all(search._words(show(" ".join(x))) for x in things):
        return []
    drop = lambda x: " ".join(x[1:] if x[0].lower() in ("the", "a", "an") and len(x) > 1 else x)
    return [(show(drop(x)), show(" ".join([*before, *x, *after])) + "?") for x in things]


def _self_check() -> None:
    from app.core.table_reasoner import _BALANCE_SHEET
    t = [search._table("r", {"kind": "generic", "cells": _BALANCE_SHEET}),
         search._table("f", {"kind": "generic", "cells": [["", "2025", "2024", "2023"], ["Revenue", "3", "2", "1"], ["Fees, fines and fares", "3", "2", "1"]]})]
    ask = lambda q: [x for _, x in split(q, t)]
    for q, want in {
        "What were revenue and net profit in 2025?": ["What were revenue in 2025?", "What were net profit in 2025?"],
        "How much did sales and costs grow?": ["How much did sales grow?", "How much did costs grow?"],
        "How much did I spend on cables and adapters?": ["How much did I spend on cables?", "How much did I spend on adapters?"],
        "revenue, tax and net profit": ["revenue?", "tax?", "net profit?"],
        "gross and net profit in 2024": ["gross profit in 2024?", "net profit in 2024?"],
        "my biggest and smallest payment": ["my biggest payment?", "my smallest payment?"],
        "price and quantity of the lamp": ["price of the lamp?", "quantity of the lamp?"], "tax and cost of sales": ["tax?", "cost of sales?"],
        "What was revenue in 2025 and how much did it grow?": ["What was revenue in 2025?", "how much did revenue grow in 2025?"],
        "property, plant and equipment and total assets": ["property, plant and equipment?", "total assets?"],
        "What was property, plant and equipment in 2025?": [], "fees fines and fares in 2024": [], "discontinued operations, net of tax in 2024": [], "revenue in 2024 and 2025": [],
        "How much did I spend between 1 and 10 March?": [], "What was revenue in 2025?": [], "Should I buy shares and bonds?": [],
    }.items():
        assert ask(q) == want, (q, ask(q))
    assert last_years("average revenue over the last two years", t) == ("average revenue in 2024 and 2025", "")
    assert last_years("revenue for the past 5 years", t) == ("revenue in 2023, 2024 and 2025", "The tables have 3 of those 5 years.")
    assert last_years("growth from last year", t)[0] == "growth from last year"
    print("parts self-check passed")


if __name__ == "__main__":
    _self_check()

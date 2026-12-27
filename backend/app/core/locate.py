"""Find the cell a question describes, from its row, its section and its column together.

"What was the highest price in the third quarter of 2008?" names a column (High), a row
(Third Quarter) and a section (2008). A cell is only accepted when EVERY word of the question is
explained by it, so a word nobody can place ("EBITDA", "Germany") means no answer here. Then the
row with the fewest words that were not asked for wins. No model is used.
Self-check:  python -m app.core.locate
"""

from __future__ import annotations

import re

from app.core import guard, search

_PHRASES = [(re.compile(p, re.I), to) for p, to in (
    (r"\boutside (of )?(the )?(u\.?\s?s\b\.?|united states|country)", " foreign "), (r"\bat the end of\b", " end "),
    (r"\bu\.\s?s\.(?!\w)|\bunited states\b|(?-i:\bUS\b)", " usa "), (r"\bs\s?&\s?p\b", " snp "),
    (r"\br\s?(&|and)\s?d\b", " research development "), (r"\bsg\s?&\s?a\b", " selling general administrative "),
    (r"\broic\b", " return invested capital "), (r"\broe\b", " return equity "), (r"\broa\b", " return assets "), (r"\beps\b", " income per share "),
    (r"\bq([1-4])\b", lambda m: f" {('first', 'second', 'third', 'fourth')[int(m[1]) - 1]} quarter "),
    (r"\b(share|stock) price", " price "), (r"\b(what|which) (share|proportion|part) of\b", " percent "), (r"%|\bper ?cent(age)?\b", " percent "),
    (r"\bpre-?tax\b", " before tax "), (r"\bnon-?(?=current|cash|operating|interest)", " non "), (r"\blong-?\s?term\b", " longterm "), (r"\bshort-?\s?term\b", " shortterm "),
    (r"\b(operating|investing|financing) cash flows?\b", r" cash \1 "), (r"\b(?<!free )cash flows?\b", " cash "),
    (r"\b((share|stock) )?(buy-?backs?|repurchases?)\b", " purchase stock "),
    (r"\bshare-?holders?\b|\bstock-?holders?\b", " holders "), (r"\bhealth care\b", " healthcare "))]
_SAME = {w: same[0] for same in (
    ["revenue", "revenues", "sales", "turnover", "sell", "sold"], ["income", "profit", "profits", "earnings"], ["loss", "losses"], ["expire", "expires", "expiry", "expiration"],
    ["high", "highest", "maximum", "peak"], ["low", "lowest", "minimum"], ["end", "ending", "closing", "close"],
    ["begin", "beginning", "opening", "start", "starting"], ["debt", "borrowing", "borrowings", "loan", "loans", "owe", "owes", "owed"],
    ["expense", "expenses", "cost", "costs"], ["tax", "taxes", "taxation"], ["foreign", "outside", "abroad", "overseas", "international"],
    ["one", "1"], ["two", "2"], ["three", "3"], ["four", "4"], ["five", "5"], ["average", "mean"], ["allocation", "weighting", "weight", "weightings"],
    ["italy", "italian"], ["spain", "spanish"], ["greece", "greek"], ["ireland", "irish"], ["portugal", "portuguese"], ["germany", "german"], ["france", "french"],
    ["japan", "japanese"], ["china", "chinese"], ["india", "indian"], ["canada", "canadian"], ["britain", "british"], ["europe", "european"],
    *([m, m[:3]] for m in "january february march april june july august september october november december".split())) for w in same}
_FILLER = frozenset("""a an the of in on at to for from by with and or is are was were be been do does did has have had what whats which who how much many
when where show tell me us my our their they them we i you its it this that there please can could give list as then so per go went gone get got
company companys document table number figure year years spent spend pay paid worth invested recorded used use due came come goes after under
ended ending during put into being made s all financial fiscal annual printed held hold holding""".split())
# Said or left out without changing which number is meant. They only help to choose.
_OPTIONAL = frozenset("total value amount end net common price payment activity activities obligation".split())
_PLAIN = _FILLER | _OPTIONAL | frozenset("less related items item ended quarter december january income expense provision provided see note".split())
# A row with one of these is another line than one asked for without it.
_OTHER_LINE = frozenset("""gross operating per before after deferred discontinued continuing other adjusted comprehensive diluted basic percent rate margin ratio
less change growth average excluding cost expense liabilities assets non current longterm shortterm effective statutory retained interest""".split())
_YEAR = re.compile(r"(19|20)\d\d")
_DATE = re.compile(r"\d+|january|february|march|april|may|june|july|august|september|october|november|december")
MOST_EXTRA = 3
_AND_OTHER = re.compile(r"(?<=\w)\s+(and|&) other\b.*", re.I | re.S)          # "Selling expenses and other costs" is still about selling expenses


def _stem(w: str) -> str:
    if w in _SAME:
        return _SAME[w]
    for end in ("ements", "ement", "ments", "ment", "ings", "ing", "ions", "ion", "ies", "ied", "ed", "es", "s", "e", "y"):
        if w.endswith(end) and len(w) - len(end) >= 4:
            return w[:-len(end)]
    return w


_OPTIONAL_STEMS, _PLAIN_STEMS = frozenset(map(_stem, _OPTIONAL)), frozenset(map(_stem, _PLAIN))
_OTHER_STEMS = frozenset(map(_stem, _OTHER_LINE))


def words(text: str, drop: frozenset = frozenset()) -> list[str]:
    for rx, to in _PHRASES:
        text = rx.sub(to, text)
    return [_stem(w) for w in search._words(text) if w not in drop]


def _asked(question: str) -> set[str]:
    return set(words(question, _FILLER))


def _label(row: dict) -> set[str]:
    return set(words(re.sub(r"\([^)]*\)?|/\s?\w+", " ", _AND_OTHER.sub("", row["label"]))))


def extra(asked: set[str], row: dict) -> set[str] | None:
    """The words of a row's name that were not asked for. None: they make it another line."""
    label = _label(row)
    if (set(words(row["label"])) - label) & asked:           # part of what was asked stands in the brackets or after "and other"
        label = set(words(row["label"]))
    more = {w for w in label - asked if w not in _PLAIN_STEMS and not _DATE.fullmatch(w)}
    # "Income tax expense" is the income tax, but "Cost of revenue" is not the revenue.
    a_cost = "expense" in label - asked and bool({"income", "revenue"} & asked) and "tax" not in asked
    if "income" in asked and "tax" in label - asked:
        return None
    if a_cost or (label - asked) & _OTHER_STEMS - {"expense", "less"} or len(more) > MOST_EXTRA:
        return None
    return more | ({"other"} if _AND_OTHER.search(row["label"]) and "other" not in asked else set())


def find(question: str, rows: list[dict]) -> tuple[list[tuple[dict, dict]], bool]:
    """-> ([(row, value)] that fit best, is the name exactly what was asked). Several rows = it could be any of them."""
    asked = _asked(question)
    need = asked - _OPTIONAL_STEMS
    years = {w for w in need if _YEAR.fullmatch(w)}
    if not need or not rows or re.search(r"\b(after|before|beyond|until)\s+(the year )?(19|20)\d\d\b", question, re.I):       # not that year itself
        return [], False
    kind = re.sub(r"\bat the end\b|\b(end|ended|ending)(?= of| (in |on )?\w* ?\d)", " ", question, flags=re.I)       # a date, not a closing balance
    fits = []
    for row in rows:
        name = set(words(f"{row['label']} {row.get('also', '')}"))
        here, about = name | set(words(row["section"])), set(words(row.get("about", "")))
        part = set(words(row.get("sums_to", "")))
        if _stem("price") in about | here:
            about |= {_stem("stock"), _stem("share")}
        bare = {w for w in set(words(row["label"])) if not _DATE.fullmatch(w)}
        a_date = not bare                          # "2008" or "September 30, 2016" is the whole name of the row
        if a_date:
            here = name = name | {_stem("balance")}
        if not (asked & here - years or a_date and years & name or bare == {"total"} and need - years):
            continue
        more = extra(asked, row)
        if more is None or guard.different_kind(kind, {**row, "label": f"{row['label']} {row.get('about', '')} {'%' * any('%' in v['value'] for v in row['values'])}"}):
            continue
        if more and not asked & _OPTIONAL_STEMS - {"end"} <= here | about:
            continue                               # neither all of what was asked nor only that
        for v in row["values"]:
            own = here | set(words(v["column"])) | ({"percent"} if "%" in v["value"] else set())
            if years and not years & own:
                continue
            left = need - own - years
            column = set(words(v["column"]))
            if left and len(row["values"]) > 1 and not (need - years) & column and not a_date and not (years & column):
                continue                           # it names a column, and not this one
            if bare == {"total"} and not asked & {"total"} and not need - years <= column:
                continue
            whole = {"total", "net"} & asked - name - set(words(v["column"]))          # asked for a total, and this row doesn't say it is one
            if "total" in whole and need - years - name - set(words(v["column"])):
                continue                           # one line of the section is not the section's total
            if more and need - years - name - set(words(v["column"])) - about - {"percent"}:
                continue                           # only the section says it: the row is one part of that section
            if left - about - part or any(w.isdigit() for w in left) or left and more:
                continue
            fits.append((len(need & own), len(asked & own), -len(more), row, v, not more and not left and not whole))
    if not fits:
        return [], False
    best = max(f[:3] for f in fits)
    top = [f for f in fits if f[:3] == best]
    one_each = not years or len(top) <= len(years)           # "in 2016" with a High and a Low for 2016
    return [(f[3], f[4]) for f in top], one_each and all(f[5] for f in top)


def same_line(item: str, rows: list[dict]) -> list[dict]:
    """The rows whose own name has every word of the item, with the fewest others."""
    asked = _asked(item)
    need = asked - _OPTIONAL_STEMS
    fits = [(len(more), r) for r in rows if need and need <= set(words(r["label"])) and (more := extra(asked, r)) is not None
            and not guard.different_kind(item, r)]
    return [r for n, r in fits if n == min(f[0] for f in fits)]


def _self_check() -> None:
    def rows(cells):
        return search.rows_of([search._table("t.pdf", {"kind": "generic", "cells": cells})])

    def got(q, r):
        found, sure = find(q, r)
        return [v["value"] for _, v in found], sure
    prices = rows([["", "Price", "Range"], ["", "High", "Low"], ["Year ended December 31, 2009:", "", ""], ["Second Quarter", "24.88", "17.54"], ["First Quarter", "21.65", "16.89"],
                   ["Year ended December 31, 2008:", "", ""], ["Second Quarter", "42.50", "32.72"], ["First Quarter", "38.06", "30.14"]])
    assert got("What was the highest share price in the second quarter of 2008?", prices) == (["42.50"], True), got("What was the highest share price in the second quarter of 2008?", prices)
    assert got("lowest price in q1 2009", prices) == (["16.89"], True) and got("dividend in q1 2009", prices)[0] == []
    blocks = rows([["", "", "Revenue", "", "", "Earnings", ""], ["", "2012", "2011", "2010", "2012", "2011", "2010"],
                   ["Energy", "27%", "26%", "21%", "39%", "36%", "30%"], ["Printing", "12%", "14%", "15%", "10%", "11%", "14%"]])
    assert got("What share of revenue came from energy in 2012?", blocks) == (["27%"], True) and got("energy earnings 2011", blocks)[0] == ["36%"]
    due = rows([["Obligations", "Total", "Less than 1 Year", "1-3 Years"], ["Long-term debt", "15", "5", "10"], ["Operating leases", "9", "3", "6"]])
    assert got("operating leases due in less than 1 year", due)[0] == ["3"] and got("total operating lease obligations", due)[0] == ["9"]
    lines = rows([["", "2025", "2024"], ["Cost of revenue", "7", "6"], ["Net pension cost (benefit)", "4", "3"], ["Operating income", "2", "1"], ["Income before income taxes", "3", "2"]])
    assert got("net pension cost 2025", lines) == (["4"], True)
    for q in ("revenue in 2025", "net income 2025", "income tax 2025", "pension assets 2025", "pension cost in 2019", "net pension cost after 2025"):
        assert got(q, lines)[0] == [], (q, got(q, lines))
    print("locate self-check passed")


if __name__ == "__main__":
    _self_check()

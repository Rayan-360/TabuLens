"""Answer a question that names no single row: "how is the company doing?", "how much did
profit grow?", "what are the biggest expenses?".

The answer is a short list of facts. Which facts belong to a topic is fixed here, and each is
worked out by calc.py from saved numbers, so a model can at most pick the wrong topic. The
heading always says what is being shown, so a wrong pick can be seen.
Self-check:  python -m app.core.brief
"""

from __future__ import annotations

import re

from app.core import calc
from app.core.analytics import _KEY_ROWS, _label
from app.core.calc import _COST, _NOT_COST
from app.core.table_reasoner import _is_ratio_label

MAX_LINES = 6

ROWS = {**_KEY_ROWS,
    "cost_of_sales": re.compile(r"^(total )?costs? of (goods sold|sales|revenues?|products? sold)$"),
    "inventories": re.compile(r"^(total )?(inventor(y|ies)|stocks?)(, net)?$"),
    "receivables": re.compile(r"^((trade|accounts) )?(receivables?|debtors)(, net)?$"),
    "payables": re.compile(r"^((trade|accounts) )?(payables?|creditors)$"),
    "tax": re.compile(r"^(provision for |total )?(income )?tax(es)?( expense| provision)?$"),
    "borrowings": re.compile(r"^(?!.*\b(proceeds|repayments?|issuance|interest|costs?|net of)\b).*\b(borrowings?|debt|loans|notes payable|overdraft)\b"),
}
_PROFITS = ["gross_profit", "operating_profit", "net_profit"]

# Everyday wording -> the lines it means. A whole phrase must match, so "profit before tax" is not "profit".
_MEANINGS = [
    ("revenue|revenues|sales|net sales|turnover|top line|income from sales|sell|sold", ["revenue"]),
    ("profit|profits|earnings", _PROFITS),
    ("net earnings|net income|net profit|bottom line|loss|losses|profit after tax", ["net_profit"]),
    ("money|make money|made money|earn|earned|money made", ["revenue", "net_profit"]),
    ("costs|cost|expenses|expense|spending|spend|outgoings", ["@expenses"]),
    ("cost of goods sold|cost goods sold", ["cost_of_sales"]),
    ("cash|cash balance|money bank|money in bank|cash bank|cash left|cash hand", ["cash"]),
    ("debt|debts|borrowings|borrowing|loans|loan|borrowed|total debt", ["borrowings"]),
    ("owe|owes|owed", ["total_liabilities", "borrowings", "payables"]),
    ("liabilities|liability", ["total_liabilities", "@liabilities"]),
    ("assets|asset", ["total_assets", "@assets"]),
    ("own|owns", ["total_assets"]),
    ("equity|net worth|worth|value|book value", ["total_equity"]),
    ("stock|stocks|inventory|inventories", ["inventories"]),
    ("receivables|customers owe|owed by customers", ["receivables"]),
    ("suppliers|owe suppliers|payables", ["payables"]),
    ("tax|taxes", ["tax"]),
    ("margin|margins|profit margin|profit margins", ["@margins"]),
]
_PHRASES = {frozenset(p.split()): lines for phrases, lines in _MEANINGS for p in phrases.split("|")}
_FILLER = frozenset("company company's companys business firm organisation organization they we them it its our their all any "
                    "total overall much more left there going up down does have has make made list show tell about me us "
                    "remaining currently now still get got compared compare with against this that some of in the a is are "
                    "say us than did do they've your you pay paid".split())


def meaning(item: str) -> list[str] | None:
    """The lines an everyday phrase stands for, or None. Every word has to be accounted for."""
    words = re.findall(r"[a-z']+", item.lower().replace("’", "'"))
    for drop in (frozenset(), _FILLER - {"make", "made"}, _FILLER):
        found = _PHRASES.get(frozenset(w for w in words if w not in drop))
        if found:
            return found
    return None


def names_something(item: str) -> bool:
    """Does it name anything in particular ("ebitda"), or only "the business", "things", "this year"?"""
    vague = _FILLER | {"things", "everything", "year", "years", "numbers", "figures", "results", "performance", "last"}
    return bool([w for w in re.findall(r"[a-z']+", item.lower().replace("’", "'")) if w not in vague])


# ---------------------------------------------------------------- reading the rows

def _years(row: dict) -> dict[int, dict]:
    return {v["year"]: v for v in row["values"] if v["year"] and calc.number(v) is not None}


class Report:
    """One document's rows, with a line printed in several tables counted once."""

    def __init__(self, rows: list[dict], fact):
        self.fact, self.rows, seen = fact, [], {}
        for r in sorted((r for r in rows if _years(r) and _amount(r) and not _is_ratio_label(r["label"])), key=lambda r: -len(_years(r))):
            kept = seen.setdefault(_label(r["label"]), r)
            if kept is r:
                self.rows.append(r)
            elif any(calc.number(_years(kept)[y]) != calc.number(v) for y, v in _years(r).items() if y in _years(kept)):
                kept["disputed"] = True            # two tables give different numbers for this line
        order = {id(r): i for i, r in enumerate(rows)}
        self.rows.sort(key=lambda r: order[id(r)])

    def find(self, name: str) -> list[dict]:
        return [r for r in self.rows if ROWS[name].match(_label(r["label"]))][:3]

    def one(self, name: str) -> dict | None:
        found = self.find(name)
        return found[0] if len(found) == 1 else None

    def group(self, name: str) -> list[dict]:
        """The single lines (no totals) that make up expenses, assets or liabilities."""
        parts = [r for r in self.rows if not re.search(r"\btotal\b", _label(r["label"]))]
        if name == "expenses":
            home = self.one("revenue")             # costs are looked for beside the revenue, not in a tax note
            return [r for r in parts if home and r["table_id"] == home["table_id"]
                    and (_COST.search(r["label"]) or re.search(r"\bexpens", r["label"], re.I)) and not _NOT_COST.search(r["label"])]
        word = {"assets": "asset", "liabilities": "liabilit"}[name]
        return [r for r in parts if word in r["section"].lower() and not re.search(r"equity", r["section"], re.I)]

    def facts(self, row: dict, years: list[int]) -> list[dict]:
        have = _years(row)
        out = [{**self.fact(row, have[y])} for y in years if y in have]
        for f in out:
            if row.get("disputed"):
                f["status"] = "needs_review"
        return out


def _name(row: dict) -> str:
    return re.sub(r"(?:\s*\.){2,}", "", row["label"]).strip(" .:")


def _amount(row: dict) -> bool:
    """Not a percentage row: "Net income 6.9%" is a share of sales, not the net income."""
    return not any("%" in v["value"] for v in row["values"])


def _line(result: dict | None, facts: list[dict]) -> dict | None:
    return result and {**{k: result[k] for k in ("text", "value", "formula", "note", "provisional")}, "facts": facts}


def number(rep: Report, row: dict, year: int | None) -> dict | None:
    have = _years(row)
    y = year or max(have)
    if y not in have:
        return None
    f = rep.facts(row, [y])[0]
    value = re.sub(r"^[\s.]+(?=\s)", "", f["value"]).strip()          # dots that lead the eye to the number
    return {"text": f"{_name(row)} {'were' if re.search(r'[^s]s$', re.split(r' of | for ', _name(row))[0]) else 'was'} {value} in {y}.", "value": value, "formula": "", "note": "",
            "provisional": f["status"] == "needs_review", "facts": [f]}


def change(rep: Report, row: dict, years: list[int]) -> dict | None:
    have = sorted(_years(row))
    pair = [years[0], years[-1]] if len(years) >= 2 else [years[0] - 1, years[0]] if years else have[-2:]
    facts = rep.facts(row, pair)
    return _line(calc.change(_name(row), *facts), facts) if len(facts) == 2 else None


def share(rep: Report, top: str, bottom: str, year: int | None, times: bool = False) -> dict | None:
    a, b = rep.one(top), rep.one(bottom)
    shared = sorted(_years(a).keys() & _years(b).keys()) if a and b else []
    y = year or (shared[-1] if shared else None)
    if y not in shared:
        return None
    facts = [*rep.facts(a, [y]), *rep.facts(b, [y])]
    return _line(calc.ratio(_name(a), _name(b), *facts, as_times=times), facts)


def _biggest(rep: Report, rows: list[dict], year: int | None, highest: bool = True) -> list[dict]:
    lines = [x for x in (number(rep, r, year) for r in rows) if x]
    latest = max((x["facts"][0]["year"] for x in lines), default=None)       # don't rank 2025 against 2019
    lines = [x for x in lines if x["facts"][0]["year"] == latest]
    return sorted(lines, key=lambda x: abs(calc.number(x["facts"][0])), reverse=highest)[:MAX_LINES]


def _margins(rep: Report, year: int | None) -> list:
    return [share(rep, p, "revenue", year) for p in _PROFITS]


# ---------------------------------------------------------------- topics

TOPICS = ("growth", "health", "profitability", "debt", "ability_to_pay", "biggest_costs", "biggest_changes")


def topic(rep: Report, name: str, years: list[int]) -> tuple[str, list[dict], str]:
    """-> (heading, lines, note)"""
    year = years[-1] if years else None
    changes = lambda *names: [change(rep, r, years) for n in names for r in rep.find(n)[:1]]
    note = ""
    if name == "growth":
        title, lines = "How the main figures changed", changes("revenue", "operating_profit", "net_profit", "total_assets", "total_equity")
    elif name == "health":
        title = "The main figures"
        lines = [*changes("revenue", "net_profit"), share(rep, "net_profit", "revenue", year),
                 share(rep, "current_assets", "current_liabilities", year, True), share(rep, "total_liabilities", "total_assets", year),
                 *[number(rep, r, year) for r in rep.find("cash")[:1]]]
    elif name == "profitability":
        title = "Profit"
        lines = [*[number(rep, r, year) for r in rep.find("net_profit")[:1]], *changes("net_profit"), *_margins(rep, year)]
        note = "A negative net profit is a loss."
    elif name == "debt":
        title = "What is owed"
        lines = [*[number(rep, r, year) for n in ("borrowings", "total_liabilities") for r in rep.find(n)],
                 share(rep, "total_liabilities", "total_assets", year)]
    elif name == "ability_to_pay":
        title = "Short-term assets against short-term debts"
        lines = [share(rep, "current_assets", "current_liabilities", year, True), *[number(rep, r, year) for r in rep.find("cash")[:1]]]
        note = "Above 1 means it has more than it has to pay within a year."
    elif name == "biggest_costs":
        title, lines = "The largest costs", _biggest(rep, rep.group("expenses"), year)
    else:
        title = "The largest changes, by amount"
        lines = sorted((x for x in (change(rep, r, years) for r in rep.rows if _label(r["label"]) != "total") if x and x["value"] not in ("0", "0%")),
                       key=lambda x: -abs(calc.number(x["facts"][1]) - calc.number(x["facts"][0])))[:MAX_LINES]
        if len({f["unit"] for x in lines for f in x["facts"]}) > 1:
            note = "These tables may use different units, so compare them before relying on the order."
    return title, [x for x in lines if x], note


def lines_for(rep: Report, wanted: list[str], op: str, years: list[int], highest: bool = True) -> list[dict]:
    """Facts about named lines. op: number | change | average | extreme."""
    out = []
    for name in wanted:
        year = years[-1] if years else None
        if name == "@margins":
            out += _margins(rep, year)
            continue
        rows = rep.group(name[1:]) if name[0] == "@" else rep.find(name)
        if name[0] == "@" and op == "number":
            out += _biggest(rep, rows, year, highest)
            continue
        for r in rows[:MAX_LINES]:
            if op == "change":
                out.append(change(rep, r, years))
            elif op in ("average", "extreme"):
                facts = rep.facts(r, [y for y in sorted(_years(r)) if not years or years[0] <= y <= years[-1]])
                made = calc.average(_name(r), facts) if op == "average" else calc.extreme(_name(r), facts, highest)
                out.append(_line(made, facts))
            else:
                out.append(number(rep, r, year))
    return [x for x in out if x][:MAX_LINES]


def _self_check() -> None:
    from app.core import search
    from app.core.ask import _fact
    from app.core.search import _table
    from app.core.table_reasoner import _BALANCE_SHEET, _INCOME

    rep = Report(search.rows_of([_table("a", {"kind": "generic", "cells": _BALANCE_SHEET}, 0),
                                 _table("a", {"kind": "generic", "cells": _INCOME}, 1)]), _fact)
    for name in TOPICS:
        title, lines, _ = topic(rep, name, [])
        assert title and lines and all(x["facts"] for x in lines), name
    assert [x["value"] for x in topic(rep, "growth", [])[1]][:3] == ["+13.8%", "+20.5%", "+20.3%"]
    assert topic(rep, "biggest_costs", [])[1][0]["value"] == "(7,300)"
    assert topic(rep, "growth", [2019])[1] == []                       # a year it does not have

    assert meaning("the company's profits") == _PROFITS and meaning("profit before tax") is None
    assert meaning("ebitda") is None and meaning("") is None and meaning("total sales") == ["revenue"]
    assert names_something("ebitda") and not names_something("the business")
    assert meaning("cost of sales") is None                            # a real row name, not "costs"
    assert [x["value"] for x in lines_for(rep, _PROFITS, "number", [2024])] == ["4,400", "2,490", "1,870"]
    assert lines_for(rep, ["@expenses"], "number", [], False)[0]["text"] == "Income tax was 750 in 2025."
    assert len(lines_for(rep, ["borrowings"], "number", [])) == 2
    assert lines_for(rep, ["revenue"], "extreme", [])[0]["value"] == "2025"
    print("brief self-check passed")


if __name__ == "__main__":
    _self_check()

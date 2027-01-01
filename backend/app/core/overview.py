"""One view of a whole document: key figures over the years, facts and warnings together,
tables that disagree with each other, and a comparison with another document.

Everything is worked out from the saved tables each time it is asked for, by fixed rules
and formulas. No model is involved and nothing is stored.

A figure's years come from one table. Years from another table are added only when the two
tables agree on a year they share, because tables in one report can differ in unit or scope.
Self-check:  python -m app.core.overview
"""

from __future__ import annotations

from app.core import calc, search
from app.core.analytics import _KEY_ROWS, _label

NAMES = {
    "revenue": "Revenue", "gross_profit": "Gross profit", "operating_profit": "Operating profit",
    "net_profit": "Net profit", "total_assets": "Total assets", "total_liabilities": "Total liabilities",
    "total_equity": "Total equity", "cash": "Cash and equivalents",
}


def _facts(rows: list[dict]) -> dict[str, list[list[dict]]]:
    """{figure: [one table's numbers by year, ...]}. A name used twice in a table is ambiguous, so not used."""
    found: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        for key in NAMES:
            if _KEY_ROWS[key].match(_label(r["label"])):
                found.setdefault((key, r["table_id"]), []).append(r)
    out: dict[str, list[list[dict]]] = {}
    for (key, _), same in found.items():
        points = [{**v, **{k: same[0][k] for k in ("label", "document_id", "document", "table_id", "table_index", "page")},
                   "number": calc.number(v)} for v in same[0]["values"] if v["year"]]
        points = sorted((p for p in points if p["number"] is not None), key=lambda p: p["year"])
        if len(same) == 1 and points:
            out.setdefault(key, []).append(points)
    return out


def _step(p: dict) -> float:
    digits = str(p["value"]).partition(".")[2]
    return 10.0 ** -sum(ch.isdigit() for ch in digits)


def _agree(a: dict, b: dict) -> bool:
    """The same amount, allowing for one table rounding more than the other."""
    return abs(a["number"] - b["number"]) <= max(_step(a), _step(b)) / 2 + 1e-9


def _rescaled(a: dict, b: dict) -> bool:
    """The same amount in another unit (1,240 thousand and 1.24 million)."""
    if not a["number"] or not b["number"] or a["unit"] != b["unit"]:
        return a["unit"] != b["unit"]
    times = abs(a["number"] / b["number"])
    times = max(times, 1 / times)
    return any(abs(times / k - 1) < 0.005 for k in (1e3, 1e6))


def _figures(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    figures, conflicts = [], []
    for key, tables in _facts(rows).items():
        tables = sorted(tables, key=len, reverse=True)
        points = {p["year"]: p for p in tables[0]}
        for other in tables[1:]:
            shared = [(points[p["year"]], p) for p in other if p["year"] in points]
            wrong = [(a, b) for a, b in shared if not _agree(a, b) and not _rescaled(a, b)]
            for p in {id(x): x for pair in wrong for x in pair}.values():
                p["status"] = "needs_review"       # one of the two is wrong, or they mean different things
            conflicts += [{"name": NAMES[key], "year": a["year"], "facts": [a, b]} for a, b in wrong]
            if shared and all(_agree(a, b) and a["unit"] == b["unit"] for a, b in shared):
                points = {**{p["year"]: p for p in other}, **points}
        ordered = [points[y] for y in sorted(points)]
        last = ordered[-2:]
        figures.append({"id": key, "name": NAMES[key], "points": ordered, "change": calc.change(NAMES[key], *last)
                        if len(last) == 2 and last[1]["year"] - last[0]["year"] == 1 else None})
    order = list(NAMES)
    return sorted(figures, key=lambda f: order.index(f["id"])), conflicts


def _insights(tables: list[dict]) -> list[dict]:
    """Each fact once. When two tables give the same one, keep the version that is confirmed."""
    out: dict[str, dict] = {}
    for t in tables:
        for i in t["item"]["analytics"]["insights"]:
            if i["text"] not in out or (out[i["text"]]["provisional"] and not i["provisional"]):
                out[i["text"]] = {**{k: i[k] for k in ("text", "formula", "provisional")},
                                  "table_index": t["index"], "page": t["item"]["page"]}
    return list(out.values())


def _warnings(tables: list[dict]) -> list[dict]:
    """What is still open, table by table. A signed-off table has been dealt with."""
    out = []
    for t in tables:
        item = t["item"]
        if item["reviewed"]:
            continue
        at = {"table_index": t["index"], "page": item["page"]}
        out += [{"kind": "check", "message": i["message"], **at} for i in item["validation"]["issues"]]
        out += [{"kind": "unusual", "message": a["message"], **at} for a in item["analytics"]["anomalies"]]
    return sorted(out, key=lambda w: w["kind"] != "check")


def _invoices(tables: list[dict]) -> list[dict]:
    """Each invoice's lines, largest first, with each one's share of all the lines."""
    out = []
    for t in tables:
        table = t["item"]["table"]
        if table.get("kind") == "generic":
            continue
        lines = [(x["description"], x["line_total"]) for x in table["line_items"] if x["line_total"] is not None]
        total = sum(v for _, v in lines)
        # A credit has no sensible share, and a line that was not read makes every share wrong.
        share = total > 0 and len(lines) == len(table["line_items"]) and all(v >= 0 for _, v in lines)
        out.append({"table_index": t["index"], "page": t["item"]["page"], "grand_total": table.get("grand_total"),
                    "provisional": t["item"]["review"]["state"] != "verified" and not t["item"]["reviewed"],
                    "lines": [{"name": n, "amount": v, "share": v / total if share else None}
                              for n, v in sorted(lines, key=lambda x: -x[1])]})
    return out


def _compare(a: list[dict], b: list[dict]) -> list[dict]:
    """Figures both documents have, each at its latest year, from the earlier to the later."""
    theirs = {f["id"]: f for f in b}
    out = []
    for f in a:
        if f["id"] not in theirs:
            continue
        mine, other = f["points"][-1], theirs[f["id"]]["points"][-1]
        same_year = mine["year"] == other["year"]
        old, new = sorted((mine, other), key=lambda p: p["year"])
        out.append({"name": f["name"], "facts": [mine, other],
                    # Two documents for one year are two companies, or a restated figure: not growth.
                    "change": None if same_year else calc.change(f["name"], old, new)})
    return out


def build(tables: list[dict], other: list[dict] | None = None) -> dict:
    """tables: one document's, from store.all_tables(); other: a second document's, to compare with."""
    figures, conflicts = _figures(search.rows_of(tables))
    return {"figures": figures, "conflicts": conflicts, "insights": _insights(tables), "warnings": _warnings(tables),
            "invoices": _invoices(tables),
            "comparison": None if other is None else _compare(figures, _figures(search.rows_of(other))[0])}


def _self_check() -> None:
    import copy

    from app.core.search import _table
    from app.core.table_reasoner import _BALANCE_SHEET, _INCOME

    def gen(cells):
        return {"kind": "generic", "cells": copy.deepcopy(cells)}

    tables = [_table("a.pdf", gen(_BALANCE_SHEET), 0), _table("a.pdf", gen(_INCOME), 1)]
    o = build(tables)
    by = {f["id"]: f for f in o["figures"]}
    assert list(by) == ["revenue", "gross_profit", "operating_profit", "net_profit",
                        "total_assets", "total_liabilities", "total_equity", "cash"], list(by)
    assert [(p["year"], p["number"]) for p in by["revenue"]["points"]] == [(2024, 10900), (2025, 12400)]
    assert by["revenue"]["change"]["value"] == "+13.8%" and by["revenue"]["points"][0]["table_index"] == 1
    assert o["conflicts"] == [] and o["warnings"] == [] and o["comparison"] is None and o["insights"]

    # A five-year summary that agrees adds its years; one that does not is reported and not mixed in.
    def summary(v2024):
        return _table("a.pdf", gen([["", "2025", "2024", "2023"], ["Revenue", "12,400", v2024, "9,800"],
                                    ["Net profit", "2,250", "1,870", "1,500"]]), 2)
    f = {f["id"]: f for f in build([*tables, summary("10,900")])["figures"]}
    assert [p["year"] for p in f["revenue"]["points"]] == [2023, 2024, 2025]
    o = build([*tables, summary("10,700")])
    assert [(c["name"], c["year"], [p["value"] for p in c["facts"]]) for c in o["conflicts"]] == [
        ("Revenue", 2024, ["10,700", "10,900"])], o["conflicts"]
    rev = o["figures"][0]
    assert [p["status"] == "needs_review" for p in rev["points"]] == [False, True, False] and rev["change"]["provisional"], rev
    assert len({i["text"] for i in o["insights"]}) == len(o["insights"])

    # The same amounts in another unit are not a disagreement, and are not mixed in either.
    small = _table("a.pdf", gen([["", "2025", "2024"], ["Revenue", "12.4", "10.9"], ["Net profit", "2.25", "1.87"]]), 2)
    o = build([*tables, small])
    assert o["conflicts"] == [] and all(p["number"] > 1000 for p in o["figures"][0]["points"]), o["conflicts"]
    rounded = _table("a.pdf", gen([["", "2025", "2024"], ["Revenue", "12,400.3", "10,899.8"], ["Net profit", "2,250.1", "1,870.2"]]), 2)
    assert build([*tables, rounded])["conflicts"] == []

    # Warnings of an unsigned table are gathered; signing it off clears them.
    bad = gen(_BALANCE_SHEET)
    bad["cells"][4][1] = "1,680"
    assert build([_table("bad", bad)])["warnings"][0]["kind"] == "check"
    assert build([_table("bad", bad, reviewed=True)])["warnings"] == []

    older = gen([["", "2023", "2022"], ["Revenue", "9,800", "9,000"], ["Net profit", "1,500", "1,200"]])
    c = build(tables, [_table("old.pdf", older)])["comparison"]
    assert [(x["name"], x["change"]["value"]) for x in c] == [("Revenue", "+26.5%"), ("Net profit", "+50.0%")], c
    assert build(tables, tables)["comparison"][0]["change"] is None      # the same year: no growth
    invoice = {"line_items": [{"description": "Desk", "qty": 1, "unit_price": 5.0, "line_total": 5.0}],
               "subtotal": 5.0, "tax": None, "grand_total": 5.0}
    o = build([_table("i.png", invoice)])
    assert o["figures"] == [] and o["conflicts"] == []
    invoice["line_items"].append({"description": "Lamp", "qty": 1, "unit_price": 15.0, "line_total": 15.0})
    got = build([_table("i.png", invoice), *tables])["invoices"]
    assert len(got) == 1 and [(x["name"], x["share"]) for x in got[0]["lines"]] == [("Lamp", 0.75), ("Desk", 0.25)] and got[0]["provisional"], got
    for amount in (-5.0, None):
        invoice["line_items"][0]["line_total"] = amount
        assert {x["share"] for x in build([_table("i.png", invoice)])["invoices"][0]["lines"]} == {None}
    print("overview self-check passed")


if __name__ == "__main__":
    _self_check()

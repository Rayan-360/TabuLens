"""Anomaly detection and insights (the Intelligence Core's analytics).

Anomalies are numbers WORTH A LOOK, never errors: an unusual value can be real.
They are kept apart from validation issues and do not change the check result.
  jump     - at least JUMP times larger/smaller than the year next to it
  outlier  - far from an otherwise steady run of 4+ years
  sign     - a negative balance that should not be negative (balance sheets only)
  invoice  - a negative amount, or the same line twice

Insights are facts computed by fixed formulas from printed values. No model writes
them. Each carries its formula and input cells, and is provisional while the table
is unverified or one of its inputs is flagged.

Years are compared only when every compared column clearly names one different
year. Segments, "2025 vs 2024" columns and repeated periods are left alone.

Pure, stdlib only. Self-check:  python -m app.core.analytics
"""

from __future__ import annotations

import re
from statistics import median

from app.core.reasoner import takes_off
from app.core.table_reasoner import Layout, Row, _fmt, _is_year, analyse

JUMP = 5.0            # times the neighbouring year
STEADY = 2.0          # other years count as steady when max/min is at most this
MIN_SHARE = 0.10      # ignore rows below 10% of the column's largest amount: small lines swing a lot
# JUMP and MIN_SHARE were chosen on the FinTabNet DEV split (scripts/eval_anomalies.py).

_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_NOT_A_PERIOD = re.compile(r"\b(vs\.?|versus|change|variance|increase|decrease|growth|eliminations?|adjustments?)(?!\w)", re.I)
_PART_YEAR = re.compile(r"\b(three|six|nine|quarters?|[1-4]q|q[1-4])\b", re.I)
_NEVER_NEGATIVE = re.compile(
    r"^(inventor(y|ies)|total (current |non-current )?assets|cash and (cash )?equivalents|"
    r"property, plant and equipment(, net)?|goodwill)$")

# Lines that routinely swing from year to year: a big change there says little.
_VOLATILE = re.compile(
    r"\b(net (income|profit|earnings|loss)|gains?|loss(es)?|impairments?|restructuring|discontinued|"
    r"(income )?tax(es)?|provisions?|proceeds|payments?|repayments?|purchases?|acquisitions?|acquired|"
    r"issuances?|repurchases?|changes?|effects?|deferred|foreign|non-?recurring|special|charges?|"
    r"reductions?|settlements?|other|forfeited|granted|exercised|adjustments?)\b", re.I)
_CASH_FLOW = re.compile(r"\b(net cash|cash flows?|(operating|investing|financing) activities)\b", re.I)

_KEY_ROWS = {
    "revenue": re.compile(r"^(total )?(net )?(revenues?|sales)$|^turnover$"),
    "gross_profit": re.compile(r"^gross profit$"),
    "operating_profit": re.compile(r"^operating (profit|income)( \(loss\))?$|^income from operations$"),
    "net_profit": re.compile(r"^net (income|profit|earnings)( \(loss\))?$|^profit for the (year|period)$"),
    "total_assets": re.compile(r"^total assets$"),
    "total_liabilities": re.compile(r"^total liabilities$"),
    "total_equity": re.compile(r"^total (stockholders[’']?|shareholders[’']?|shareowners[’']?)? ?equity$"),
    "cash": re.compile(r"^cash and (cash )?equivalents$"),
    "current_assets": re.compile(r"^total current assets$"),
    "current_liabilities": re.compile(r"^total current liabilities$"),
}
_NAMES = {"revenue": "Revenue", "net_profit": "Net profit", "total_assets": "Total assets"}


def _label(text: str) -> str:
    """Lower-case label without leader dots or a footnote mark like '(1)'."""
    t = re.sub(r"(?:\s*\.){2,}|…", " ", text.lower())
    t = re.sub(r"\s*\(\d\)\s*$", "", t.strip())
    return re.sub(r"\s+", " ", t).strip(" :.")


def _shown(r: Row) -> str:
    """The row's label as people should read it, without trailing leader dots."""
    return re.sub(r"(?:\s*\.){2,}\s*$", "", r.label).strip() or f"Row {r.idx + 1}"


def period_columns(layout: Layout, cells: list[list[str]]) -> list[tuple[int, int]]:
    """[(year, column)], oldest first; empty when the columns are not clearly years."""
    out = []
    for c in layout.additive_cols:
        name = layout.col_names[c]
        years = set(_YEAR.findall(name))
        if len(years) != 1 or _NOT_A_PERIOD.search(name):
            continue
        out.append((int(years.pop()), c))
    years = [y for y, _ in out]
    if len(out) < 2 or len(set(years)) != len(years):
        return []                                  # segments or quarters: the same year repeats
    header = " ".join(" ".join(r) for r in cells[:layout.header_rows])
    if _PART_YEAR.search(header):
        return []                                  # a three-month column next to a full year
    for row in cells[layout.header_rows:]:         # a heading part-way down changes the periods
        if sum(_is_year(row[c]) for _, c in out if c < len(row)) >= 2:
            return []
    return sorted(out)


# ---------------------------------------------------------------- anomalies

def _cell(r: Row, c: int) -> dict:
    return {"row": r.idx, "col": c}


def _row_changes(r: Row, periods: list[tuple[int, int]], floor: dict[int, float]) -> list[dict]:
    """Outlier or year-on-year jump in one row (at most one flag per row)."""
    pts = [(y, c, r.vals[c]) for y, c in periods if r.vals.get(c)]      # skips blanks and zeros
    if len(pts) < 2 or len({v > 0 for *_, v in pts}) != 1:
        return []                                  # a change of sign has no meaningful ratio
    if all(abs(v) < floor[c] for _, c, v in pts):
        return []
    name = _shown(r)

    if len(pts) >= 4:
        for y, c, v in pts:
            others = [abs(o) for _, k, o in pts if k != c]
            mid = median(others)
            if max(others) / min(others) <= STEADY and not (mid / JUMP < abs(v) < mid * JUMP):
                return [{"kind": "outlier", **_cell(r, c),
                         "message": f"'{name}' is {_fmt(v)} in {y}, but about "
                                    f"{_fmt(mid if v > 0 else -mid)} in the other years."}]

    best = None
    for (y0, c0, v0), (y1, c1, v1) in zip(pts, pts[1:]):
        if y1 - y0 != 1:
            continue                               # a missing year in between: not comparable
        times = max(abs(v1 / v0), abs(v0 / v1))
        if times >= JUMP and (best is None or times > best[0]):
            best = (times, y0, v0, y1, c1, v1, c0)
    if best is None:
        return []
    times, y0, v0, y1, c1, v1, c0 = best
    word = "larger" if abs(v1) > abs(v0) else "smaller"
    return [{"kind": "jump", **_cell(r, c1), "other_col": c0,
             "message": f"'{name}' went from {_fmt(v0)} in {y0} to {_fmt(v1)} in {y1} "
                        f"({times:.1f} times {word}). Check both values."}]


def find_anomalies(table: dict) -> list[dict]:
    if table.get("kind") != "generic":
        return _invoice_anomalies(table)
    cells = table.get("cells", [])
    layout = analyse(cells)
    periods = period_columns(layout, cells)
    if not periods:
        return []
    rows = [r for r in layout.rows if r.kind in ("detail", "total")]
    floor = {c: MIN_SHARE * max((abs(r.vals[c]) for r in rows if r.vals.get(c) is not None), default=0)
             for _, c in periods}

    out = []
    if not any(_CASH_FLOW.search(" ".join(row)) for row in cells):
        for r in rows:
            if not _VOLATILE.search(r.label):
                out += _row_changes(r, periods, floor)

    # "Inventories (50)" is a normal CHANGE in a cash-flow statement, so signs are
    # judged only where the table is clearly a balance sheet.
    labels = {_label(r.label) for r in rows}
    if "total assets" in labels and any("liabilities" in l for l in labels):
        for r in rows:
            if not _NEVER_NEGATIVE.match(_label(r.label)):
                continue
            for y, c in periods:
                if (r.vals.get(c) or 0) < 0:
                    out.append({"kind": "sign", **_cell(r, c),
                                "message": f"'{_shown(r)}' is negative in {y} ({_fmt(r.vals[c])}), "
                                           "which is unusual for this balance."})
    return out


def _invoice_anomalies(table: dict) -> list[dict]:
    out, seen = [], {}
    for i, it in enumerate(table.get("line_items", [])):
        for f in ("qty", "unit_price", "line_total"):
            if (it[f] or 0) < 0 and not (it["qty"] is None and takes_off(it.get("description"))):
                out.append({"kind": "invoice", "row": i, "field": f,
                            "message": f"Line {i + 1} has a negative {f.replace('_', ' ')} "
                                       f"({_fmt(it[f])}). Expected only on credits or returns."})
        key = (_label(str(it.get("description") or "")), it["qty"], it["unit_price"])
        if key[0] and it["qty"] is not None and key in seen:
            out.append({"kind": "invoice", "row": i, "field": "line_total",
                        "message": f"Line {i + 1} repeats line {seen[key] + 1} "
                                   f"({it['description']}). It may be billed twice."})
        seen.setdefault(key, i)
    return out


# ---------------------------------------------------------------- insights

def _key_rows(layout: Layout) -> dict[str, Row]:
    """Rows with a known meaning. A name found twice is ambiguous and is not used."""
    found: dict[str, list[Row]] = {}
    for r in layout.rows:
        if r.kind in ("detail", "total"):
            for key, rx in _KEY_ROWS.items():
                if rx.match(_label(r.label)):
                    found.setdefault(key, []).append(r)
    return {k: v[0] for k, v in found.items() if len(v) == 1}


def make_insights(table: dict, review_state: str, anomalies: list[dict]) -> list[dict]:
    """[{"text", "formula", "inputs": [{"row","col"}], "provisional"}]"""
    if table.get("kind") != "generic":
        return _invoice_insights(table, review_state, anomalies)
    cells = table.get("cells", [])
    layout = analyse(cells)
    periods = period_columns(layout, cells)
    if not periods:
        return []
    key = _key_rows(layout)
    flagged = {(a["row"], c) for a in anomalies for c in (a.get("col"), a.get("other_col")) if c is not None}
    year, col = periods[-1]
    out = []

    def add(text: str, formula: str, inputs: list[tuple[Row, int]]):
        at = [(r.idx, c) for r, c in inputs]
        out.append({"text": text, "formula": formula,
                    "inputs": [{"row": r, "col": c} for r, c in at],
                    "provisional": review_state != "verified" or any(x in flagged for x in at)})

    prev_year, prev_col = periods[-2]
    if year - prev_year == 1:
        for k, name in _NAMES.items():
            r = key.get(k)
            if r is None:
                continue
            new, old = r.vals.get(col), r.vals.get(prev_col)
            if new is None or old is None:
                continue
            shown = f"{_fmt(old)} to {_fmt(new)}"
            if old > 0 and new >= 0:
                pct = (new - old) / old * 100
                verb = "was unchanged" if new == old else f"{'grew' if pct > 0 else 'fell'} {abs(pct):.1f}%"
                add(f"{name} {verb} in {year} ({shown}).",
                    f"({_fmt(new)} - {_fmt(old)}) / {_fmt(old)}", [(r, col), (r, prev_col)])
            else:                                  # a percentage of a loss or of zero misleads
                add(f"{name} went from {shown} in {year}.", "values as printed", [(r, col), (r, prev_col)])

    def ratio(top: str, bottom: str, text: str, as_pct: bool):
        a, b = key.get(top), key.get(bottom)
        x, y = (a.vals.get(col) if a else None), (b.vals.get(col) if b else None)
        if x is None or y is None or y <= 0:
            return
        value = f"{x / y * 100:.1f}%" if as_pct else f"{x / y:.2f}"
        add(text.format(value=value, year=year), f"{_fmt(x)} / {_fmt(y)}", [(a, col), (b, col)])

    ratio("gross_profit", "revenue", "Gross margin was {value} in {year}.", True)
    ratio("operating_profit", "revenue", "Operating margin was {value} in {year}.", True)
    ratio("net_profit", "revenue", "Net margin was {value} in {year}.", True)
    ratio("current_assets", "current_liabilities",
          "Current assets were {value} times current liabilities in {year}.", False)
    ratio("total_liabilities", "total_assets", "Liabilities equalled {value} of total assets in {year}.", True)
    return out


def _invoice_insights(table: dict, review_state: str, anomalies: list[dict]) -> list[dict]:
    items = table.get("line_items", [])
    sub, tax = table.get("subtotal"), table.get("tax")
    out = []

    def add(text: str, formula: str):
        out.append({"text": text, "formula": formula, "inputs": [],
                    "provisional": review_state != "verified" or bool(anomalies)})

    if not sub or sub <= 0:
        return out
    if len(items) >= 2 and all((i["line_total"] or -1) >= 0 for i in items):
        top = max(items, key=lambda i: i["line_total"])
        if top["line_total"] <= sub:
            add(f"The largest line is {top['description']}: {top['line_total'] / sub * 100:.1f}% of the subtotal.",
                f"{_fmt(top['line_total'])} / {_fmt(sub)}")
    if tax is not None and tax >= 0:
        add(f"Tax is {tax / sub * 100:.2f}% of the subtotal.", f"{_fmt(tax)} / {_fmt(sub)}")
    return out


def analyse_table(table: dict, review: dict) -> dict:
    anomalies = find_anomalies(table)
    return {"anomalies": anomalies, "insights": make_insights(table, review["state"], anomalies)}


# ---------------------------------------------------------------- self-check

def _self_check() -> None:
    import copy

    from app.core.table_reasoner import _BALANCE_SHEET, _INCOME

    def gen(cells):
        return {"kind": "generic", "cells": cells}

    ok = {"state": "verified"}
    for cells in (_INCOME, _BALANCE_SHEET):
        assert find_anomalies(gen(cells)) == [], find_anomalies(gen(cells))

    texts = [i["text"] for i in analyse_table(gen(_INCOME), ok)["insights"]]
    assert "Revenue grew 13.8% in 2025 (10,900 to 12,400)." in texts, texts
    assert "Gross margin was 41.1% in 2025." in texts and "Net margin was 18.1% in 2025." in texts, texts
    texts = [i["text"] for i in analyse_table(gen(_BALANCE_SHEET), ok)["insights"]]
    assert "Current assets were 1.95 times current liabilities in 2025." in texts, texts
    assert "Liabilities equalled 45.2% of total assets in 2025." in texts, texts

    # An extra digit: worth a look, and insights that use it become provisional.
    inc = copy.deepcopy(_INCOME)
    inc[1][1] = "124,000"
    a = analyse_table(gen(inc), ok)
    assert [x["kind"] for x in a["anomalies"]] == ["jump"] and a["anomalies"][0]["row"] == 1, a
    assert all(i["provisional"] for i in a["insights"] if "Revenue" in i["text"] or "margin" in i["text"])
    assert all(i["provisional"] for i in analyse_table(gen(_INCOME), {"state": "needs_review"})["insights"])

    years = ["", "2025", "2024", "2023", "2022", "2021"]
    a = find_anomalies(gen([years, ["Revenue", "105", "102", "1,010", "99", "97"], ["Costs", "50", "49", "48", "47", "46"]]))
    assert [(x["kind"], x["row"], x["col"]) for x in a] == [("outlier", 1, 3)], a

    # Negative inventory is odd on a balance sheet, normal in a cash-flow statement.
    bs = copy.deepcopy(_BALANCE_SHEET)
    bs[4][1] = "(1,860)"
    assert [x["kind"] for x in find_anomalies(gen(bs))] == ["sign"]
    assert find_anomalies(gen([["", "2025", "2024"], ["Net income", "100", "90"], ["Inventories", "(50)", "(40)"]])) == []

    # Not years: segments, change columns, repeated periods, part-year headings.
    body = [["Sales", "1,000", "10"], ["Costs", "900", "9"]]
    for head in (["", "Retail", "Online"], ["", "2025", "2025 vs. 2024"], ["", "Retail 2025", "Online 2025"],
                 ["Six months ended", "2025", "2024"]):
        assert find_anomalies(gen([head] + body)) == [], head
    assert find_anomalies(gen([["", "2025", "2023"]] + body)) == []          # years not adjacent

    # No percentage growth from a loss.
    t = [i["text"] for i in analyse_table(gen([["", "2025", "2024"], ["Revenue", "100", "90"],
                                               ["Net income (loss)", "20", "(10)"]]), ok)["insights"]]
    assert "Net profit went from -10 to 20 in 2025." in t, t

    line = {"description": "Desk", "qty": 2, "unit_price": 50.0, "line_total": 100.0}
    inv = {"line_items": [line, dict(line)], "subtotal": 200.0, "tax": 20.0}
    a = analyse_table(inv, ok)
    assert "repeats line 1" in a["anomalies"][0]["message"], a
    assert any("Tax is 10.00%" in i["text"] for i in a["insights"]), a
    print("analytics self-check passed")


if __name__ == "__main__":
    _self_check()

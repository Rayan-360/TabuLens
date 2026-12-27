"""Find the table rows that can answer a question (the retrieval half of RAG).

Every saved table becomes one entry per labelled row, with its values, where they
came from, and how far EACH number can be trusted:

  reviewed      a person signed the table off
  needs_review  a check failed in its column (any number there may be the wrong one),
                or it was read with low confidence, or it is unusual
  checked       it is part of a check that passed (which allows for rounding)
  unchecked     no check covers it

Ranking is SQLite full-text search (BM25 with word stems) over a TEMPORARY in-memory
index built for each question. It is therefore never out of date, and deleting a
document leaves no second copy behind. No model is needed.

This module reads the tables it is given and does not touch the database.
Self-check:  python -m app.core.search
"""

from __future__ import annotations

import re
import sqlite3
from difflib import get_close_matches
from typing import Callable

from app.core.analytics import period_columns
from app.core.table_reasoner import HEADER_WORDS, analyse

MAX_QUESTION = 500
CLOSE = 0.88           # spelling similarity for OCR slips ("liabillities")

_WORD = re.compile(r"[^\W_]+")
_UNIT = re.compile(r"\b(thousand|million|billion|crore|lakh)s?\b|['\u2019]000s?\b", re.I)
_STOP = frozenset(
    "a an the of in on at to for from by with and or is are was were be been do does did has have had "
    "what whats which who how much many when where why give show tell me us my our their its it this that "
    "there company companys document table value number amount figure please can you year years".split())
# Different words for the same line. Kept short: each entry must be a true accounting synonym.
_SYNONYMS = [
    {"revenue", "revenues", "sales", "turnover", "sell", "sold"},
    {"profit", "income", "earnings"},
    {"debt", "borrowings", "loans"},
    {"inventory", "inventories"},
    {"receivable", "receivables", "debtors"},
    {"payable", "payables", "creditors"},
    {"capex", "expenditure"},
    {"ppe", "property", "plant", "equipment"},
    {"tax", "taxes", "taxation"},
]


# ---------------------------------------------------------------- tables -> rows

def statuses(item: dict, layout) -> Callable[[int, int], str]:
    """status(row, column) for every cell of a generic table."""
    checks = item["validation"].get("checks", [])
    failed_cols = {c["col"] for c in checks if not c["ok"]} | {i.get("col") for i in item["validation"]["issues"]}
    covered = {(r, c["col"]) for c in checks if c["ok"] for r in [c["row"], *c.get("inputs", [])]}
    doubtful = {(x.get("row"), x.get("col")) for x in item["review"].get("low_confidence", [])}
    for a in item["analytics"]["anomalies"]:
        doubtful |= {(a["row"], a.get("col")), (a["row"], a.get("other_col"))}

    def status(r: int, c: int) -> str:
        if item["reviewed"]:
            return "reviewed"
        if c in failed_cols or (r, c) in doubtful:
            return "needs_review"
        return "checked" if (r, c) in covered else "unchecked"
    return status


def _headings(cells: list[list[str]], layout) -> tuple[int, dict[int, str], str]:
    """(first row of numbers, a name for each column, every heading of the table).

    The layout names a column by the text right above it. Two things need more: a heading row with
    digits in it ("Less than 1 Year"), and one heading over a group of columns ("Revenue" over
    2012, 2011, 2010, next to "Earnings" over the same three years).
    """
    first, cols = layout.header_rows, layout.numeric_cols
    text = lambda r, c: cells[r][c].strip() if c < len(cells[r]) else ""
    while first < min(len(cells), 6):
        filled = [t for c in cols if (t := text(first, c))]
        if len(filled) < 2 or not all((re.search(r"[A-Za-z]{3}", t) or re.fullmatch(r"\d{1,2}, (19|20)\d\d|\(\w{1,3}\)", t)) and not re.fullmatch(r"[\d.,]+ (years?|months?|days?)", t) for t in filled):
            break
        first += 1
    names = {c: " ".join(t for h in range(first) if (t := text(h, c))) or layout.col_names[c] for c in cols}
    for line in range(first):                      # the row that repeats: "2012 2011 2012 2011" or "High Low High Low"
        low = [text(line, c) for c in cols]
        size = next((n for n in range(2, len(cols) // 2 + 1) if len(cols) % n == 0 and all(low) and len(set(low[:n])) == n
                     and low == low[:n] * (len(cols) // n)), 0)
        if size:
            for at in range(0, len(cols), size):
                group = cols[at:at + size]
                over = " ".join(t for h in range(first) if h != line for c in group if (t := text(h, c)))
                names.update({c: f"{over} {text(line, c)}".strip() for c in group})
            break
    return first, names, " ".join(t.strip() for r in cells[:first] for t in r if t.strip())


def _generic_rows(item: dict) -> list[dict]:
    cells = item["table"]["cells"]
    layout = analyse(cells)
    years = {c: y for y, c in period_columns(layout, cells)}      # empty unless the columns are clearly years
    printed = {(m.group(1) or "thousand").lower() + "s"
               for r in cells[:layout.header_rows] for m in _UNIT.finditer(" ".join(r))}
    unit = printed.pop() if len(printed) == 1 else ""              # as printed in the headings, if it is
    status = statuses(item, layout)

    first, names, about = _headings(cells, layout)

    # A first section heading directly under the column names ("Current assets") is
    # counted as a header row by the layout: pick it up from there.
    # "Domestic" and "Foreign" that add up to "Income before taxes" are both income.
    parts_of = {r: layout_row.label for k in item["validation"].get("checks", []) if k["ok"] for layout_row in layout.rows
                if layout_row.idx == k["row"] for r in k.get("inputs", [])}
    dated = lambda text: re.search(r"\b(19|20)\d\d\b", text)          # "2016" holds for every line below it, totals too
    out, section = [], ""
    if layout.header_rows > 1:
        last = cells[layout.header_rows - 1]
        filled = [c for c, text in enumerate(last) if text.strip()]
        if filled == [layout.label_col] and not (
                any(w in last[layout.label_col].lower() for w in HEADER_WORDS) and not re.search(r"\b(19|20)\d\d\W*$", last[layout.label_col])):
            section = last[layout.label_col].strip()
    for row in layout.rows:
        if row.idx < first:
            continue
        if row.kind == "section":
            section = row.label
            continue
        values = [{"key": f"{row.idx}:{c}", "column": names[c], "value": cells[row.idx][c].strip(),
                   "status": status(row.idx, c), "year": years.get(c), "unit": unit}
                  for c in layout.numeric_cols if row.vals.get(c) is not None]
        if row.label and values:
            out.append({"label": row.label, "section": section if row.kind != "total" or dated(section) else "", "values": values, "about": about, "sums_to": parts_of.get(row.idx, ""),
                        "also": " ".join(t for c, t in enumerate(cells[row.idx]) if c != layout.label_col and c not in layout.numeric_cols)})
        if row.kind == "total" and not dated(section):
            section = ""                           # the block is closed; do not label what follows
    return out


def _invoice_rows(item: dict) -> list[dict]:
    t = item["table"]
    failed = {i["location"] for i in item["validation"]["issues"]}
    low = {(x.get("row"), x.get("field")) for x in item["review"].get("low_confidence", [])}
    low |= {(a["row"], a.get("field")) for a in item["analytics"]["anomalies"]}
    checked = {k for c in item["validation"].get("checks") or [] if c["ok"] for k in (c["key"], *c["uses"])}

    def value(key: str, column: str, v, row: int | None, field: str, bad: bool) -> dict:
        status = ("reviewed" if item["reviewed"] else "needs_review" if bad or (row, field) in low
                  else "checked" if key in checked else "unchecked")
        return {"key": key, "column": column, "value": f"{v:,.2f}".removesuffix(".00"), "status": status,
                "year": None, "unit": ""}

    out = []
    for i, line in enumerate(t.get("line_items", [])):
        bad_line = f"line_items[{i}]" in failed
        out.append({"label": str(line.get("description") or f"Line {i + 1}"), "section": "Invoice line", "values": [
            value(f"line:{i}:{f}", column, line[f], i, f, bad_line or (f == "line_total" and "subtotal" in failed))
            for f, column in (("qty", "Quantity"), ("unit_price", "Unit price"), ("line_total", "Line total"))
            if line.get(f) is not None]})                                      # not printed, or not read
    for field, label, bad in (("subtotal", "Subtotal", {"subtotal", "grand_total"} & failed),
                              ("tax", "Tax", {"grand_total"} & failed), ("grand_total", "Grand total", {"grand_total"} & failed)):
        if t.get(field) is not None:
            out.append({"label": label, "section": "Invoice totals", "values": [
                value(f"total:{field}", "Amount", t[field], None, field, bool(bad))]})
        if field == "tax":
            out += [{"label": x["label"], "section": "Invoice totals", "values": [
                value(f"extra:{i}:amount", "Amount", x["amount"], i, "extra", "grand_total" in failed)]}
                for i, x in enumerate(t.get("extras") or [])]
    return out


def rows_of(tables: list[dict]) -> list[dict]:
    """tables: [{"document_id", "document", "index", "item"}] (store.all_tables)."""
    out = []
    for t in tables:
        item = t["item"]
        make = _generic_rows if item["table"].get("kind") == "generic" else _invoice_rows
        for row in make(item):
            out.append({**row, "document_id": t["document_id"], "document": t["document"],
                        "table_index": t["index"], "table_id": item["id"], "version": item["version"],
                        "page": item["page"]})
    return out


# ---------------------------------------------------------------- ranking

def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower().replace("’", "").replace("'", ""))


def _expand(words: list[str], vocabulary: set[str]) -> dict[str, set[str]]:
    """Each question word -> the words that count as a match for it."""
    out = {}
    spellable = [v for v in vocabulary if len(v) >= 6 and v.isalpha()]
    for w in dict.fromkeys(words):
        if w in _STOP:
            continue
        same = {w}.union(*(s for s in _SYNONYMS if w in s))
        for s in list(same):
            if len(s) >= 6 and s.isalpha():
                same.update(get_close_matches(s, spellable, n=5, cutoff=CLOSE))
        out[w] = same
    return out


def search(question: str, tables: list[dict], limit: int = 8) -> list[dict]:
    """The best-matching rows, best first; [] when no row's own text matches.

    A row must match on its label or section. Matching only a file name or a year
    would return every row of a table, which is not evidence for anything.
    """
    rows = rows_of(tables)
    words = _words(question[:MAX_QUESTION])
    if not rows or not words:
        return []
    texts = [(r["label"], r["section"], r["document"], " ".join(v["column"] for v in r["values"])) for r in rows]
    terms = _expand(words, {w for t in texts for part in t for w in _words(part)})
    if not terms:
        return []

    # Words are plain letters and digits, and quoted, so nothing typed can act as query syntax.
    any_of = " OR ".join(f'"{s}"' for same in terms.values() for s in sorted(same))
    con = sqlite3.connect(":memory:")
    try:
        con.execute("CREATE VIRTUAL TABLE rows USING fts5(label, section, document, columns, "
                    "tokenize = 'porter unicode61')")
        con.executemany("INSERT INTO rows(rowid, label, section, document, columns) VALUES (?, ?, ?, ?, ?)",
                        ((i, *(" ".join(_words(part)) for part in t)) for i, t in enumerate(texts)))
        text_match = {i for i, in con.execute("SELECT rowid FROM rows WHERE rows MATCH ?",
                                              (f"{{label section}} : ({any_of})",))}
        ranked = con.execute("SELECT rowid, bm25(rows, 10, 2, 3, 2) FROM rows WHERE rows MATCH ?",
                             (any_of,)).fetchall()
        # How many of the question's words (not their synonyms) each row covers.
        covers: dict[int, int] = {}
        for same in terms.values():
            group = " OR ".join(f'"{s}"' for s in sorted(same))
            for i, in con.execute("SELECT rowid FROM rows WHERE rows MATCH ?", (group,)):
                covers[i] = covers.get(i, 0) + 1
    finally:
        con.close()

    best = sorted(((i, s) for i, s in ranked if i in text_match),
                  key=lambda x: (-covers.get(x[0], 0), x[1], len(texts[x[0]][0]), x[0]))
    return [rows[i] for i, _ in best[:limit]]


def covers(item: str, row: dict) -> bool:
    """Is every word of the item in this row's own text? Two words at least: one alone proves little."""
    words = [w for w in _words(item) if w not in _STOP]
    text = set(_words(" ".join([row["label"], row["section"], *(v["column"] for v in row["values"])])))
    return len(words) >= 2 and all(same & text for same in _expand(words, text).values())


# ---------------------------------------------------------------- self-check

def _table(name: str, table: dict, index: int = 0, reviewed: bool = False) -> dict:
    from app.core import analytics, reasoner, review, table_reasoner
    validation = (table_reasoner.validate if table.get("kind") == "generic" else reasoner.validate)(table)
    rev = review.assess(table, validation)
    return {"document_id": name, "document": name, "index": index, "item": {
        "id": f"{name}-{index}", "version": 1, "page": index + 1, "table": table, "validation": validation,
        "review": rev, "analytics": analytics.analyse_table(table, rev), "reviewed": reviewed}}


def _self_check() -> None:
    import copy

    from app.core.table_reasoner import _BALANCE_SHEET, _INCOME

    def gen(cells):
        return {"kind": "generic", "cells": copy.deepcopy(cells)}

    ocr = copy.deepcopy(_BALANCE_SHEET)
    for row in ocr:
        row[0] = row[0].upper().replace("LIABILITIES", "LIABILLITIES")
    invoice = {"line_items": [{"description": "Monitor Arm", "qty": 2, "unit_price": 95.0, "line_total": 150.0},
                              {"description": "Desk Lamp", "qty": 8, "unit_price": 22.5, "line_total": 180.0}],
               "subtotal": 330.0, "tax": None, "grand_total": 330.0}
    tables = [_table("northwind.pdf", gen(_BALANCE_SHEET), 0), _table("northwind.pdf", gen(_INCOME), 1),
              _table("scan.png", gen(ocr)), _table("furnishings.png", invoice)]

    def top(q, only=None):
        hits = search(q, [t for t in tables if only is None or t["document"] == only])
        return hits[0]["label"] if hits else None

    for q, want in {
        "What was the revenue in 2025?": "Revenue",
        "How much were sales in 2024?": "Revenue",                       # synonym
        "What is the turnover?": "Revenue",
        "net profit": "Net profit",
        "What were the company's net earnings?": "Net profit",
        "What was the gross profit in FY2025?": "Gross profit",
        "How much tax was paid?": "Income tax",
        "What is the total of current assets?": "Total current assets",
        "inventory in 2025": "Inventories",
        "long term debt": "Long-term borrowings",
        "How much are the total liabilities?": "Total liabilities",
        "operating expenses total": "Total operating expenses",
    }.items():
        assert top(q, "northwind.pdf") == want, (q, top(q, "northwind.pdf"))
    assert top("total liabilities", "scan.png") == "TOTAL LIABILLITIES"     # OCR spelling
    assert top("unit price of the monitor arm") == "Monitor Arm"
    assert top("grand total", "furnishings.png") == "Grand total"
    hits = search("inventories in scan", tables)
    assert hits[0]["document"] == "scan.png", hits[0]                       # the file name breaks the tie

    # No evidence -> no rows, and typed text can never act as query syntax.
    for q in ("", "   ", "what is the", "2025", "northwind", "What is the weather in Paris?", "!!! ??? ***"):
        assert search(q, tables) == [], (q, search(q, tables)[:1])
    for q in ('revenue" OR "1"="1', "revenue NEAR(", "label:revenue", "revenue*", "revenue AND NOT", "(((revenue", "x" * 9999):
        search(q, tables)
    assert search("revenue", []) == []

    # Trust is per number.
    def statuses(t):
        return {v["key"]: v["status"] for r in rows_of([t]) for v in r["values"]}
    assert set(statuses(tables[0]).values()) == {"checked"}, statuses(tables[0])

    bad = gen(_BALANCE_SHEET)
    bad["cells"][4][1] = "1,680"                     # 2025 stock wrong: any 2025 number may be the culprit
    s = statuses(_table("bad", bad))
    assert all(v == ("needs_review" if k.endswith(":1") else "checked") for k, v in s.items()), s
    assert set(statuses(_table("bad", bad, reviewed=True)).values()) == {"reviewed"}

    mixed = gen([["", "2025", "2024"], ["Cash", "10", "20"], ["Stock", "30", "40"], ["Total", "40", "60"],
                 ["Employees", "7", "6"]])
    mixed["confidence"] = [[1, 1, 1], [1, 0.5, 1], [1, 1, 1], [1, 1, 1], [1, 1, 1]]
    s = statuses(_table("mixed", mixed))
    assert (s["1:1"], s["2:1"], s["4:1"]) == ("needs_review", "checked", "unchecked"), s

    jump = gen([["", "2025", "2024"], ["Sales", "124,000", "10,900"], ["Capex", "1,620", "1,490"]])
    s = statuses(_table("jump", jump))
    assert s == {"1:1": "needs_review", "1:2": "needs_review", "2:1": "unchecked", "2:2": "unchecked"}, s

    s = statuses(tables[3])
    assert s["line:0:qty"] == "needs_review" and s["line:1:qty"] == "checked" and s["total:grand_total"] == "checked", s
    assert "total:tax" not in s                      # a missing value is not a fact
    broken = {**invoice, "grand_total": 999.0}
    s = statuses(_table("broken", broken))
    assert s["total:subtotal"] == s["total:grand_total"] == "needs_review", s

    # Sections: shown for the rows inside a block, never carried past its total.
    by_label = {r["label"]: r["section"] for r in rows_of([tables[0]])}
    assert by_label["Inventories"] == "Current assets" and by_label["Total assets"] == "", by_label

    years = {(v["column"], v["year"], v["unit"]) for r in rows_of([tables[1]]) for v in r["values"]}
    assert years == {("FY2025", 2025, ""), ("FY2024", 2024, "")}, years
    scaled = gen([["In millions", "2025", "2024"], ["Sales", "12", "10"], ["Tax", "2", "1"]])
    assert {v["unit"] for r in rows_of([_table("scaled", scaled)]) for v in r["values"]} == {"millions"}
    print("search self-check passed")


if __name__ == "__main__":
    _self_check()

"""Generic FinancialReasoner: validates ANY extracted financial table.

The invoice reasoner (reasoner.py) knows one fixed layout. Heterogeneous tables
(balance sheets, income statements, segment breakdowns, multi-year columns)
need the rules to be *found* in the table instead of hardcoded. This module:

  1. Reads the layout: header rows, the label column, numeric (e.g. year) columns,
     and classifies every row as section header / detail / total.
  2. Checks every total cell against the aggregation patterns financial tables use:
       - sum of the detail rows in its block         (Total current assets)
       - sum of the previous k totals                 (Total assets = TCA + TNCA)
       - first row minus the rest                      (Gross profit = Revenue - COGS)
       - previous total +/- the rows after it          (Net income = PBT - Tax)
       - sum of all detail rows in the section
  3. Checks accounting identities: Total assets = Total liabilities + equity.
  4. Checks a "Total" column (row sums) and a "%" column (adds up to 100).

Root cause: a total that only fails because an EARLIER total was misread is not
reported again (it is re-checked with the earlier total's expected value).
Each issue names the lowest-confidence input as the likely culprit.

Pure, stdlib only. Run standalone to self-check:  python -m app.core.table_reasoner
"""

from __future__ import annotations

import difflib
import itertools
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache

from app.core.structurer import parse_number

DASHES = {"-", "–", "—", "nil", "Nil", "NIL"}
TOTAL_WORDS = ("total", "subtotal", "sub-total", "sub total")
NET_WORDS = (
    "net income", "net profit", "net loss", "net earnings", "gross profit", "gross margin",
    "operating income", "operating profit", "operating loss", "profit before", "profit after",
    "income before", "loss before", "earnings before", "ebit", "ebitda", "profit for",
    "loss for", "net cash", "net increase", "net decrease", "net change", "net assets",
)
_YEAR_RE = re.compile(r"^(?:fy\s?)?(?:19|20)\d{2}(?:[-/]\d{2,4})?\b(.*)$", re.I)
_MONTH_RE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\b", re.I)
_DAY_RE = re.compile(r"^\d{1,2},?$")
HEADER_WORDS = ("year", "ended", "months", "quarter", "thousands", "millions", "billions",
                "except", "fiscal", "as of", "as at", "period")
# Measures that do not add up down a column: a total's margin is not the sum of the margins above.
NON_ADDITIVE_COL = ("%", "percent", "average", "ratio", "margin", "per share", "yield", "rate",
                    "useful life", "in years", "price")
NON_ADDITIVE_ROW = ("per share", "per unit", "per diluted", "per basic", "margin", "ratio", "percent",
                    "%", "yield", "average", "rate of", "eps")
NON_ADDITIVE_EXACT = {"basic", "diluted", "basic and diluted", "basic:", "diluted:"}


def _word_re(words) -> re.Pattern:
    """Match whole words only: "ratio" must not match "operations" or "corporation"."""
    return re.compile("|".join(re.escape(w) if w == "%" else rf"\b{re.escape(w)}s?\b" for w in words))


_NON_ADDITIVE_COL_RE = _word_re(NON_ADDITIVE_COL)
_NON_ADDITIVE_ROW_RE = _word_re(NON_ADDITIVE_ROW)
# "Quoted prices in active markets" is the standard heading for level 1 fair values: amounts, not unit prices.
_QUOTED_PRICES_RE = re.compile(r"\bquoted (?:market )?prices?\b")
MAX_TOTAL_LABEL = 90       # longer "labels" are descriptions that merely mention a total
_LEADER_DOTS_RE = re.compile(r"(?:\.\s*){2,}|…")     # "Total . . . . ." printed to fill the line


def _decimals(v: float) -> int:
    for k in range(5):
        if abs(v * 10 ** k - round(v * 10 ** k)) < 1e-6:
            return k
    return 4


def _num(text: str) -> float | None:
    t = (text or "").strip()
    if not t:
        return None
    if t in DASHES or re.sub(r"^[\s.…$€£]+", "", t) in DASHES:         # ". . . $ —" is nothing, as "—" is
        return 0.0
    if _MONTH_RE.search(t):
        return None                               # a date ("December 31, 2003"), not an amount
    return parse_number(t)


def _is_year(text: str) -> bool:
    """'2025', 'FY2025', '2024-25', '2005 As Restated (1)': a column heading, not an amount."""
    m = _YEAR_RE.match((text or "").strip())
    return bool(m) and not re.search(r"\d{3,}", m.group(1))


def _header_like(row: list[str]) -> bool:
    """A heading row: no amounts, only years, or day numbers next to words like 'Year ended'."""
    nums = [c for c in row if c.strip() and _num(c) is not None]
    if all(_is_year(c) for c in nums):
        return True
    text = " ".join(row).lower()
    if _MONTH_RE.search(text) and all(_is_year(c) or re.fullmatch(r"\d{1,2},", c.strip()) for c in nums):
        return True                               # "December | 31," : the comma says it is a date, not an amount
    return (all(_is_year(c) or _DAY_RE.match(c.strip()) for c in nums)
            and any(w in text for w in HEADER_WORDS))


def _says_current(label: str) -> bool:
    """'current' or 'non-current', also with a letter misread ('NON-CURIENT')."""
    return any(difflib.SequenceMatcher(None, w, full).ratio() >= 0.8
               for w in re.findall(r"[a-z]+", label.lower()) for full in ("current", "noncurrent"))


def _is_total_label(label: str) -> bool:
    l = _LEADER_DOTS_RE.sub(" ", label.lower()).strip()
    if len(l) > MAX_TOTAL_LABEL:
        return False
    return any(w in l for w in TOTAL_WORDS) or any(l.startswith(w) or w in l for w in NET_WORDS)


def _is_ratio_label(label: str) -> bool:
    """EPS, margins, ratios, averages: real numbers, but never added to or from a total."""
    l = re.sub(r"[\s.]+$", "", label.lower().strip())
    return l in NON_ADDITIVE_EXACT or bool(_NON_ADDITIVE_ROW_RE.search(l))


def _fmt(v: float) -> str:
    return f"{v:,.2f}" if abs(v - round(v)) > 1e-9 else f"{v:,.0f}"


@dataclass
class Row:
    idx: int                       # row index in the grid
    label: str
    vals: dict[int, float | None]  # numeric column -> value
    kind: str = "detail"           # section | detail | total


@dataclass
class Layout:
    header_rows: int
    label_col: int
    numeric_cols: list[int]
    col_names: dict[int, str]
    rows: list[Row] = field(default_factory=list)
    additive_cols: list[int] = field(default_factory=list)   # amounts that add down the column
    percent_cols: list[int] = field(default_factory=list)
    unit: dict[int, float] = field(default_factory=dict)     # smallest printed step, e.g. 0.1 or 1


# ---------------------------------------------------------------- 1. layout

def analyse(cells: list[list[str]]) -> Layout:
    """The same cells give the same, shared Layout: read it, never change it."""
    return _analyse(tuple(map(tuple, cells)))


@lru_cache(maxsize=4096)
def _analyse(cells: tuple[tuple[str, ...], ...]) -> Layout:
    n_cols = max((len(r) for r in cells), default=0)
    grid = [list(r) + [""] * (n_cols - len(r)) for r in cells]

    # Header rows: leading heading rows (years, "Year ended December 31", "(in thousands)").
    header_rows = 0
    for row in grid[:6]:
        if _header_like(row):
            header_rows += 1
        else:
            break
    body = grid[header_rows:]

    # Label column: the one with the most text (non-numeric) cells.
    def text_count(c):
        return sum(1 for r in body if r[c].strip() and _num(r[c]) is None)
    label_col = max(range(n_cols), key=lambda c: (text_count(c), -c)) if n_cols else 0

    # Numeric columns: mostly numbers in the body.
    numeric_cols = []
    for c in range(n_cols):
        if c == label_col:
            continue
        filled = [r[c] for r in body if r[c].strip()]
        nums = [v for v in filled if _num(v) is not None]
        if len(nums) >= min(2, sum(any(x.strip() for x in r) for r in body)) > 0 and len(nums) >= 0.6 * len(filled):
            numeric_cols.append(c)

    col_names = {}
    for c in numeric_cols:
        name = " ".join(grid[h][c].strip() for h in range(header_rows) if grid[h][c].strip())
        col_names[c] = name or f"column {c + 1}"

    layout = Layout(header_rows, label_col, numeric_cols, col_names)
    for c in numeric_cols:
        filled = [r[c] for r in body if r[c].strip() and _num(r[c]) is not None]
        pct_values = sum("%" in v for v in filled) * 2 >= len(filled) > 0
        name = col_names[c].lower()
        if pct_values or "%" in name or "percent" in name:
            layout.percent_cols.append(c)
        elif not _NON_ADDITIVE_COL_RE.search(_QUOTED_PRICES_RE.sub("", name)):
            layout.additive_cols.append(c)
        values = [abs(_num(v)) for v in filled]
        layout.unit[c] = 10.0 ** -max((_decimals(v) for v in values), default=0)
    for i, r in enumerate(body, start=header_rows):
        vals = {c: _num(r[c]) for c in numeric_cols}
        label = r[label_col].strip()
        has_vals = any(v is not None for v in vals.values())
        if not has_vals:
            kind = "section" if label else "blank"
        elif not label and all(_is_year(r[c]) for c in numeric_cols if vals[c] is not None):
            kind = "section"                     # a repeated heading row mid-table ("2003 | 2002")
            vals = {c: None for c in numeric_cols}
        elif _is_ratio_label(label):
            kind = "ratio"                       # EPS / margin / ratio: kept out of every sum
        elif _is_total_label(label) or not label:
            kind = "total"                       # an unlabeled numeric row is usually a total line
        else:
            kind = "detail"
        if kind != "blank":
            layout.rows.append(Row(i, label, vals, kind))
    return layout


# ---------------------------------------------------------------- 2. totals

Cand = tuple[str, float, list[int], str]


def _candidates(rows: list[Row], pos: int, c: int, val) -> list[Cand]:
    """Possible expected values for the total at rows[pos], column c.

    val(row, c) gives the value to use for a row (extracted, or corrected).
    Returns [(rule description, expected value, grid rows used, rule family)]; the
    family names the pattern ("block", "k_totals:2", ...) so it can be compared
    across columns.
    """
    before = rows[:pos]
    sec_start = max((i + 1 for i, r in enumerate(before) if r.kind == "section"), default=0)
    blk_start = max((i + 1 for i, r in enumerate(before) if r.kind in ("section", "total")), default=0)

    def vals(rs):
        out = [(r, val(r, c)) for r in rs]
        return [(r, v) for r, v in out if v is not None]

    block = vals([r for r in before[blk_start:] if r.kind == "detail"])
    section = vals([r for r in before[sec_start:] if r.kind == "detail"])
    totals = vals([r for r in before if r.kind == "total"])

    cands: list[Cand] = []
    if block:
        n = len(block)
        cands.append((f"sum of the {n} row{'s' if n > 1 else ''} above",
                      sum(v for _, v in block), [r.idx for r, _ in block], "block"))
    if len(block) >= 2:
        (r0, v0), rest = block[0], block[1:]
        cands.append((f"'{r0.label}' minus the {len(rest)} row{'s' if len(rest) > 1 else ''} below it",
                      v0 - sum(v for _, v in rest), [r.idx for r, _ in block], "first_minus_rest"))
    if len(section) > len(block):
        cands.append(("sum of all rows in the section", sum(v for _, v in section),
                      [r.idx for r, _ in section], "section"))
    everything = vals([r for r in before[sec_start:] if r.kind in ("detail", "total")])
    if len(everything) >= 2 and len(everything) > len(section):
        # Cash-flow style: Operating + Investing + Financing (+ FX) = Net change in cash.
        cands.append((f"sum of all {len(everything)} rows above", sum(v for _, v in everything),
                      [r.idx for r, _ in everything], "everything"))
    last_total = max((i for i, r in enumerate(before) if r.kind == "total"), default=-1)
    since = vals([r for r in before[last_total + 1:] if r.kind == "detail"])
    if len(since) > max(len(block), len(section)):
        # Across a sub-heading: "Federal tax / Increase (reduction) in tax: / State / Other / <total>".
        cands.append((f"sum of the {len(since)} rows above", sum(v for _, v in since),
                      [r.idx for r, _ in since], "since_last_total"))
    for k in range(2, min(4, len(totals)) + 1):
        last = totals[-k:]
        cands.append((f"sum of the {k} totals above ({', '.join(repr(r.label) for r, _ in last)})",
                      sum(v for _, v in last), [r.idx for r, _ in last], f"k_totals:{k}"))
    if len(totals) >= 2:
        (ra, a), (rb, b) = totals[-2], totals[-1]
        cands.append((f"'{ra.label}' minus '{rb.label}'", a - b, [ra.idx, rb.idx], "total_diff"))
    if totals:
        lt_row, lt = totals[-1]
        after = vals([r for r in before if r.kind == "detail" and r.idx > lt_row.idx])
        if after:
            s = sum(v for _, v in after)
            used = [lt_row.idx] + [r.idx for r, _ in after]
            cands.append((f"'{lt_row.label}' minus the rows after it", lt - s, used, "total_minus_after"))
            cands.append((f"'{lt_row.label}' plus the rows after it", lt + s, used, "total_plus_after"))
    return cands


def _tolerance(layout: Layout, c: int, n_inputs: int) -> float:
    """Rounding allowance for a sum of n_inputs printed values in column c.

    Each printed value, the total included, is rounded to the column's unit
    (1, 0.1, 0.01 ...), so each can be off by half a unit: the sum may honestly
    differ by up to 0.5 * unit * (n_inputs + 1). A misread digit moves a value by
    a whole unit or more at its position.
    """
    unit = layout.unit.get(c, 1.0)
    return 0.5 * unit * (n_inputs + 1) + 1e-9


# ---------------------------------------------------------------- public API

def _check(cells: list[list[str]], conf: list[list[float]], layout: Layout) -> tuple[list[dict], list[dict]]:
    """Run every check for the current row classification -> (issues, checks)."""
    rows = layout.rows

    issues, checks = [], []
    corrected: dict[tuple[int, int], float] = {}   # (grid row, col) -> expected value of a failed total

    def extracted(r: Row, c: int):
        return r.vals.get(c)

    def fixed(r: Row, c: int):
        return corrected.get((r.idx, c), r.vals.get(c))

    def conf_of(row_idx: int, c: int) -> float:
        try:
            return float(conf[row_idx][c])
        except (IndexError, TypeError, ValueError):
            return 1.0

    def suspect(used_rows: list[int], c: int, total_row: int) -> str | None:
        """Lowest-confidence cell among the inputs and the total itself."""
        cand = [(conf_of(i, c), i) for i in used_rows + [total_row]]
        p, i = min(cand)
        if p >= 0.85:
            return None
        lbl = cells[i][layout.label_col] if layout.label_col < len(cells[i]) else ""
        return f"'{lbl.strip()}' was read with low confidence ({p:.0%}), so it is the likely misread"

    def add_issue(r: Row, c: int, kind: str, expected: float, rule: str, used: list[int],
                  involved: list[tuple[int, int]] | None = None):
        actual = r.vals[c]
        col = layout.col_names.get(c, f"column {c + 1}")
        msg = (f"'{r.label or 'Unlabelled total'}' ({col}) should be {_fmt(expected)} "
               f"({rule}), but was read as {_fmt(actual)}.")
        issue = {"location": f"cell[{r.idx}][{c}]", "row": r.idx, "col": c, "kind": kind,
                 "expected": round(expected, 2), "actual": actual, "message": msg,
                 "cells": [list(x) for x in involved or sorted({(i, c) for i in [*used, r.idx]})]}
        s = suspect(used, c, r.idx)
        if s:
            issue["suspect"] = s
        issues.append(issue)
        corrected[(r.idx, c)] = expected

    # 2. every total row, corroborated across its columns.
    #    A real total follows the SAME pattern in every year/segment column; a misread
    #    breaks one column. So a pattern is trusted only if it holds in at least half
    #    the columns, and the columns that break it are flagged. A row that fits no
    #    pattern anywhere is not a sum of the rows shown (a "selected data" line such as
    #    Total assets in a 5-year summary): it is left unverified, not reported.
    for pos, r in enumerate(rows):
        if r.kind != "total":
            continue
        per_col: dict[int, tuple[list[Cand], list[Cand], list[Cand]]] = {}
        for c in layout.additive_cols:
            actual = r.vals.get(c)
            if actual is None:
                continue
            cands = _candidates(rows, pos, c, extracted)
            if not cands:
                continue                          # nothing above it to check against
            fits = lambda cd: abs(cd[1] - actual) <= _tolerance(layout, c, len(cd[2]))
            ok_ext = [cd for cd in cands if fits(cd)]
            # Passes once earlier misread totals are corrected -> downstream, not a new error.
            ok_fix = [] if ok_ext else [cd for cd in _candidates(rows, pos, c, fixed) if fits(cd)]
            per_col[c] = (cands, ok_ext, ok_fix)
        if not per_col:
            continue

        support = Counter(fam for _, ok_ext, ok_fix in per_col.values() for fam in {cd[3] for cd in ok_ext + ok_fix})
        family, votes = support.most_common(1)[0] if support else (None, 0)
        established = family if votes and votes * 2 >= len(per_col) else None
        if established is None and len(per_col) == 1:
            # One column, nothing to corroborate with: trust only an explicit "Total"
            # row with at least two rows above it to add up.
            cands = next(iter(per_col.values()))[0]
            if any(w in r.label.lower() for w in TOTAL_WORDS) and any(
                    cd[3] == "block" and len(cd[2]) >= 2 for cd in cands):
                established = "block"
        if established is None:
            continue                              # not a sum of the rows shown: unverifiable

        for c, (cands, ok_ext, ok_fix) in per_col.items():
            if ok_ext or ok_fix:
                pick = sorted(ok_ext or ok_fix, key=lambda cd: cd[3] != established)[0]
                note = "" if ok_ext else " (after correcting an earlier total)"
                checks.append({"row": r.idx, "col": c, "rule": pick[0] + note, "ok": True, "inputs": pick[2]})
            else:
                # Report the established pattern (closest variant) for this column.
                pool = [cd for cd in cands if cd[3] == established] or cands
                rule, expected, used, _ = min(pool, key=lambda cd: abs(cd[1] - r.vals[c]))
                checks.append({"row": r.idx, "col": c, "rule": rule, "ok": False})
                # Any number that a version of this pattern adds up may be the misread one.
                near = sorted({(i, c) for cd in pool for i in cd[2]} | {(r.idx, c)})
                add_issue(r, c, "total", expected, rule, used, near)

    # 3. accounting identity: Total assets = Total liabilities and equity
    def find(pred):
        return next((r for r in rows if pred(r.label.lower())), None)
    # Loose word matching: OCR often misspells long words ("LIABILLITIES").
    ta = find(lambda l: "total" in l and "asset" in l and not _says_current(l))
    tle = find(lambda l: "total" in l and "liab" in l and ("equity" in l or "capital" in l))
    if ta and tle:
        for c in layout.additive_cols:
            a, le = fixed(ta, c), tle.vals.get(c)
            if a is None or le is None:
                continue
            ok = abs(a - le) <= _tolerance(layout, c, 1)
            checks.append({"row": tle.idx, "col": c, "rule": "Assets = Liabilities + Equity", "ok": ok})
            if not ok and (tle.idx, c) not in corrected:
                add_issue(tle, c, "identity", a, f"must equal Total assets", [ta.idx])

    # 4a. a "Total" column = sum of the other numeric columns in the row
    #     ("Total 2017" adds only the other 2017 columns). Corroborated across rows:
    #     the relation must hold in at least half the rows before a row is flagged.
    for c in layout.additive_cols:
        name = layout.col_names[c]
        if "total" not in name.lower():
            continue
        others = [o for o in layout.additive_cols if o != c and not _is_year(layout.col_names[o])]
        year = re.search(r"(?:19|20)\d{2}", name)
        if year:
            others = [o for o in others if year.group() in layout.col_names[o]]
        if len(others) < 2:
            continue
        results = []
        for r in rows:
            if r.vals.get(c) is None or any(r.vals.get(o) is None for o in others):
                continue
            expected = sum(r.vals[o] for o in others)
            results.append((r, expected, abs(expected - r.vals[c]) <= _tolerance(layout, c, len(others))))
        if not results or sum(ok for *_, ok in results) * 2 < len(results):
            continue                              # not a row-total column after all
        for r, expected, ok in results:
            checks.append({"row": r.idx, "col": c, "rule": "row total across columns", "ok": ok})
            if not ok and (r.idx, c) not in corrected:
                add_issue(r, c, "row_total", expected, "sum across the row", [r.idx],
                          sorted((r.idx, o) for o in [*others, c]))

    # 4b. a share-of-total "%" column adds up to 100. Only when the table itself says so
    #     (a total row of ~100%): a "% change" column has no such row and never adds up.
    for c in layout.percent_cols:
        hundred = next((r for r in rows if r.kind == "total" and r.vals.get(c) is not None
                        and abs(r.vals[c] - 100) <= 0.5), None)
        if hundred is None:
            continue
        details = [r for r in rows if r.kind == "detail" and r.idx < hundred.idx and r.vals.get(c) is not None]
        if len(details) >= 2:
            s = sum(r.vals[c] for r in details)
            ok = abs(s - 100) <= _tolerance(layout, c, len(details))
            checks.append({"row": details[-1].idx, "col": c, "rule": "percentages add up to 100", "ok": ok})
            if not ok:
                col = layout.col_names[c]
                issues.append({"location": f"col[{c}]", "row": details[-1].idx, "col": c, "kind": "percent",
                               "expected": 100, "actual": round(s, 2), "cells": [[r.idx, c] for r in details],
                               "message": f"The {col} column adds up to {s:g}%, not 100%."})

    return issues, checks


MOST_PARTS = 40          # shortcut: a longer sum is not looked for, raise it if real tables need more


def _more_sums(layout: Layout, checks: list[dict], issues: list[dict]) -> list[dict]:
    """Passing checks for sums that no name or layout rule finds: a row that neighbouring rows add up to.

    Numbers also add up by luck, so one match proves little. A sum counts only if it works in every column, and
    in at least 3 of them, or in 2 when the row is also named like a total. It never reports a problem: a sum that
    breaks somewhere is left out. Luck was measured with scripts/eval_sums.py.
    """
    rows = [r for r in layout.rows if r.kind in ("detail", "total")
            and any(r.vals.get(c) is not None for c in layout.additive_cols)]
    settled = {k["row"] for k in checks if k["ok"] and k.get("inputs")} | {i["row"] for i in issues}
    known = {frozenset([k["row"], *k["inputs"]]) for k in checks if k["ok"] and k.get("inputs")}
    out = []
    # Above first: "orders - cancelled = shipped" is also "orders = cancelled + shipped", which reads oddly.
    for where, (i, r) in itertools.product(("above", "below"), enumerate(rows)):
        cols = [c for c in layout.additive_cols if r.vals.get(c) is not None]
        need = 2 if r.kind == "total" else 3
        if r.idx in settled or len({r.vals[c] for c in cols if r.vals[c]}) < need:
            continue
        best = None                               # (columns that prove it, parts, rule)
        near = rows[max(0, i - MOST_PARTS):i][::-1] if where == "above" else rows[i + 1:i + 1 + MOST_PARTS]
        total, filled = dict.fromkeys(cols, 0.0), dict.fromkeys(cols, 0)
        for n, part in enumerate(near, start=1):
            for c in cols:
                v = part.vals.get(c) or 0
                total[c] += v
                filled[c] += v != 0
            if n < 2:
                continue
            ways = [(f"sum of the {n} rows {where}", total)]
            if where == "above":
                ways.append((f"'{part.label}' minus the {n - 1} row{'s' if n > 2 else ''} below it",
                             {c: 2 * (part.vals.get(c) or 0) - total[c] for c in cols}))
            for rule, value in ways:
                if all(abs(value[c] - r.vals[c]) <= _tolerance(layout, c, n) for c in cols):
                    proof = len({r.vals[c] for c in cols if r.vals[c] and filled[c] >= 2})
                    if proof >= need and (best is None or proof > best[0]):
                        best = (proof, near[:n], rule)
        if best and frozenset([r.idx, *(p.idx for p in best[1])]) not in known:
            known.add(frozenset([r.idx, *(p.idx for p in best[1])]))
            settled.add(r.idx)
            out += [{"row": r.idx, "col": c, "rule": best[2], "ok": True,
                     "inputs": sorted(p.idx for p in best[1] if p.vals.get(c) is not None)} for c in cols]
    return out


def _is_soft_total(row: Row) -> bool:
    """'Net cash from investing' or 'Operating profit' can be a result OR an input to a
    later total; only rows that say 'total' are certainly totals."""
    l = row.label.lower()
    return bool(l) and not any(w in l for w in TOTAL_WORDS)


def validate(table: dict) -> dict:
    """table = {"cells": [[str]], "confidence": [[float]] (optional)}.

    Returns {"status": "ok"|"error", "issues": [...], "checks": [...], "layout": {...}}
      issue = {location, row, col, kind, expected, actual, message, cells, suspect?}
              cells = [row, col] of every number the failed check used (see suggest.py)
      check = {row, col, rule, ok}
    """
    cells = table.get("cells", [])
    conf = table.get("confidence") or [[1.0] * len(r) for r in cells]
    layout = analyse(cells)
    issues, checks = _check(cells, conf, layout)

    # A failing "soft" total may really be an input row (cash-flow summaries:
    # "Net cash used in investing" feeds "Net increase in cash"). Demote it to a
    # detail row, top-most first, and keep that reading only if a verified total
    # then USES it as an input and no passing check is lost. A wrong "Net profit"
    # on the last line feeds nothing, so it is still reported.
    tried: set[int] = set()
    while True:
        soft = sorted({i["row"] for i in issues if i["kind"] == "total" and i["row"] not in tried
                       and _is_soft_total(next(r for r in layout.rows if r.idx == i["row"]))})
        if not soft:
            break
        row = next(r for r in layout.rows if r.idx == soft[0])
        tried.add(row.idx)
        row.kind = "detail"
        new_issues, new_checks = _check(cells, conf, layout)
        feeds = any(c["ok"] and row.idx in c.get("inputs", []) for c in new_checks)
        if feeds and sum(c["ok"] for c in new_checks) >= sum(c["ok"] for c in checks):
            issues, checks = new_issues, new_checks
        else:
            row.kind = "total"
    checks = checks + _more_sums(layout, checks, issues)

    return {
        "status": "error" if issues else "ok",
        "issues": issues,
        "checks": checks,
        "layout": {
            "header_rows": layout.header_rows,
            "label_col": layout.label_col,
            "numeric_cols": layout.numeric_cols,
            "row_kinds": {r.idx: r.kind for r in layout.rows},
        },
    }


# ---------------------------------------------------------------- self-check

_BALANCE_SHEET = [
    ["", "2025", "2024"],
    ["Current assets", "", ""],
    ["Cash and equivalents", "1,250", "980"],
    ["Trade receivables", "2,340", "2,110"],
    ["Inventories", "1,860", "1,720"],
    ["Total current assets", "5,450", "4,810"],
    ["Non-current assets", "", ""],
    ["Property, plant and equipment", "8,900", "8,450"],
    ["Intangible assets", "1,150", "1,200"],
    ["Total non-current assets", "10,050", "9,650"],
    ["Total assets", "15,500", "14,460"],
    ["Current liabilities", "", ""],
    ["Trade payables", "1,940", "1,780"],
    ["Short-term borrowings", "860", "910"],
    ["Total current liabilities", "2,800", "2,690"],
    ["Non-current liabilities", "", ""],
    ["Long-term borrowings", "4,200", "4,500"],
    ["Total liabilities", "7,000", "7,190"],
    ["Equity", "", ""],
    ["Share capital", "3,000", "3,000"],
    ["Retained earnings", "5,500", "4,270"],
    ["Total equity", "8,500", "7,270"],
    ["Total liabilities and equity", "15,500", "14,460"],
]

_INCOME = [
    ["", "FY2025", "FY2024"],
    ["Revenue", "12,400", "10,900"],
    ["Cost of sales", "(7,300)", "(6,500)"],
    ["Gross profit", "5,100", "4,400"],
    ["Selling expenses", "1,200", "1,050"],
    ["Administrative expenses", "900", "860"],
    ["Total operating expenses", "2,100", "1,910"],
    ["Operating profit", "3,000", "2,490"],
    ["Income tax", "750", "620"],
    ["Net profit", "2,250", "1,870"],
]


def _check_more_sums() -> None:
    def extra(*rows):
        v = validate({"cells": [["", "2025", "2024", "2023"], *rows]})
        return v["issues"], [(k["row"], k["col"], k["inputs"]) for k in v["checks"]]
    parts = ["Freight", "120", "115", "98"], ["Transit", "61", "70", "55"]
    want = [(3, c, [1, 2]) for c in (1, 2, 3)]
    assert extra(*parts, ["Railway business", "181", "185", "153"]) == ([], want)            # no word says it is a total
    assert extra(*parts, ["Railway business", "181", "185", "154"])[1] == want               # rounded in one year
    assert extra(*parts, ["Railway business", "181", "185", "190"]) == ([], [])              # breaks: neither proof nor alarm
    assert extra(*parts, ["Railway business", "181", "185", ""]) == ([], [])                 # two years could be luck
    assert extra(*parts, ["Railway business", "181", "", ""]) == ([], [])
    assert extra(["Railway business", "181", "185", "153"], *parts, ["Bus", "7", "8", "9"], ["Tram", "3", "2", "4"],
                 ["Road", "10", "10", "13"])[1][:3] == [(3, c, [1, 2]) for c in (1, 2, 3)]          # each sum is listed once
    assert extra(["All", "15", "19", "24"], ["A", "4", "6", "7"], ["B", "9", "5", "8"], ["C", "2", "8", "9"])[1]
    assert extra(["Orders", "181", "185", "153"], ["Less cancelled", "61", "70", "55"], ["Samples", "9", "8", "7"],
                 ["Shipped", "111", "107", "91"])[1] == [(4, c, [1, 2, 3]) for c in (1, 2, 3)]


def _self_check() -> None:
    _check_more_sums()
    assert _num(". . . $ —") == 0.0 and _num(". . . 11.4") == 11.4 and _header_like(["", "December", "31,"]) and not _header_like(["December", "12", "15"])
    import copy

    v = validate({"cells": _BALANCE_SHEET})
    assert v["status"] == "ok", v["issues"]
    assert len(v["checks"]) >= 14

    # A misread detail cell: flagged once, at its block total.
    bs = copy.deepcopy(_BALANCE_SHEET)
    bs[4][1] = "1,680"                                   # Inventories 2025 misread
    conf = [[1.0] * 3 for _ in bs]
    conf[4][1] = 0.55
    v = validate({"cells": bs, "confidence": conf})
    assert [i["location"] for i in v["issues"]] == ["cell[5][1]"], v["issues"]
    assert "Inventories" in v["issues"][0]["suspect"]

    # A misread subtotal: flagged once; Total assets is NOT double-reported.
    bs = copy.deepcopy(_BALANCE_SHEET)
    # One misread letter in "non-current" must not turn that row into "Total assets".
    typo = [list(r) for r in bs]
    typo[9][0] = "TOTAL NON-CURIENT ASSETS"
    assert validate({"cells": typo})["status"] == "ok"
    bs[9][2] = "9,950"                                   # Total non-current assets 2024 misread
    v = validate({"cells": bs})
    assert [i["location"] for i in v["issues"]] == ["cell[9][2]"], v["issues"]

    v = validate({"cells": _INCOME})
    assert v["status"] == "ok", v["issues"]

    inc = copy.deepcopy(_INCOME)
    inc[3][1] = "5,400"                                  # Gross profit 2025 wrong
    v = validate({"cells": inc})
    assert v["issues"][0]["location"] == "cell[3][1]", v["issues"]

    inc = copy.deepcopy(_INCOME)
    inc[9][1] = "2,520"                                  # Net profit 2025 wrong: a soft total, still flagged
    v = validate({"cells": inc})
    assert [i["location"] for i in v["issues"]] == ["cell[9][1]"], v["issues"]

    # Real cash-flow summary (FinTabNet PPL 2009): "Net cash ..." rows are inputs, not totals.
    cash = [
        ["", "2009", "2008", "2007"],
        ["Net Cash Provided by Operating Activities", "$ 1,852", "$ 1,589", "$ 1,571"],
        ["Net Cash Used in Investing Activities", "(880)", "(1,627)", "(614)"],
        ["Net Cash Provided by (Used in) Financing Activities", "(1,271)", "721", "(1,326)"],
        ["Effect of Exchange Rates on Cash and Cash Equivalents", "", "(13)", "5"],
        ["Net Increase (Decrease) in Cash and Cash Equivalents", "$ (299)", "$ 670", "$ (364)"],
    ]
    v = validate({"cells": cash})
    assert v["status"] == "ok" and sum(c["ok"] for c in v["checks"]) == 3, v
    cash[5][2] = "$ 760"
    v = validate({"cells": cash})
    assert [i["location"] for i in v["issues"]] == ["cell[5][2]"], v["issues"]

    # Whole words only: these ordinary rows once vanished from every sum.
    for label in ("Income from operations", "Discontinued operations", "Corporation tax", "Next steps"):
        assert not _is_ratio_label(label), label
    for label in ("Operating margin", "Current ratio", "Profit margins", "Earnings per share", "Basic", "% of sales"):
        assert _is_ratio_label(label), label
    lay = analyse([["", "Corporate", "Operations", "Tax rate"], ["Sales", "10", "20", "5"], ["Costs", "4", "6", "5"]])
    assert lay.additive_cols == [1, 2], lay

    from app.core.structurer import parse_number
    assert parse_number("Total . . . . . . $115,734") == 115734

    # Leader dots are not part of a label's length (FinTabNet AKAM 2006). Long text still is.
    assert _is_total_label("Total purchase consideration" + " ." * 60)
    assert _is_total_label("Total purchase consideration" + "." * 90)
    assert not _is_total_label("Amounts in this note are described further in the discussion of "
                               "the total cost of each plan by year")
    akam = [["", "(In thousands)"], ["Common stock issued", "$121,536"], ["Fair value of stock options", "18,239"],
            ["Transaction costs", "2,459"], ["Total purchase consideration" + " ." * 60, "$142,234"]]
    v = validate({"cells": akam})
    assert v["status"] == "ok" and len(v["checks"]) == 1, v
    akam[4][1] = "$142,284"
    assert validate({"cells": akam})["status"] == "error"

    # "Quoted Prices" (fair value, level 1) holds amounts (FinTabNet HAL 2009). Other prices don't add up.
    fair = [["", "Quoted Prices in Active Markets", "Observable Inputs", "Unobservable Inputs", "Total"],
            ["Equity securities", "126", "-", "-", "126"], ["Bonds", "-", "78", "-", "78"],
            ["Other assets", "35", "2", "71", "108"]]
    v = validate({"cells": fair})
    assert v["status"] == "ok" and len(v["checks"]) == 3, v
    fair[1][4] = "726"
    assert [i["location"] for i in validate({"cells": fair})["issues"]] == ["cell[1][4]"]
    assert analyse([["", "Average price", "Shares"], ["May", "10", "20"], ["June", "4", "6"]]).additive_cols == [2]

    print("table_reasoner self-check passed:",
          "balance sheet, income statement, detail misread, subtotal misread, gross/net profit errors,",
          "cash-flow summary, leader dots")


if __name__ == "__main__":
    _self_check()

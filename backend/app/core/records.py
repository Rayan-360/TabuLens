"""Questions about tables that are lists: one row per payment, item, person or product.

A company report is asked for one named number in one year. A list is asked other things:
"how much did I spend on groceries in March?" has to find several rows and add them up.

  view()   reads any table as typed columns (date, number, text) and rows
  read()   turns a question into: what to do, which column, which rows, which dates
  answer() does it, in plain code

Nothing here knows about a kind of document. The few words that need such knowledge ("spend"
means the money-out column) are in guides.py. Every word of the question must be explained by
the table, the dates or ordinary language. If one is left over ("Spotify"), there is no answer.
A model is only asked whether rows belong to a wider group ("food"), and that is always said.
Self-check:  python -m app.core.records
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import median
from typing import Callable

from app.core import search
from app.core.analytics import period_columns
from app.core.guides import INVOICE_LINES, INVOICE_WORDS, Guide, guide_for
from app.core.structurer import _total_kind
from app.core.table_reasoner import _is_total_label, _num, analyse

MAX_FACTS = 200
MAX_NAMES = 40         # most row names a model is asked about

# ---------------------------------------------------------------- dates

_MONTHS = {m: i for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
_MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_DATES = [("dMy", re.compile(rf"^(\d{{1,2}})(?:st|nd|rd|th)?[\s/.-]*{_MONTH}\.?[\s,/.-]*(\d{{4}}|\d{{2}})?$", re.I)),
          ("Mdy", re.compile(rf"^{_MONTH}\.?[\s/.-]*(\d{{1,2}})(?:st|nd|rd|th)?[\s,/.-]*(\d{{4}})?$", re.I)),
          ("ymd", re.compile(r"^(\d{4})[/.-](\d{1,2})[/.-](\d{1,2})$")),
          ("n", re.compile(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})$"))]


def _date_parts(text: str) -> tuple[str, tuple] | None:
    for kind, rx in _DATES:
        m = rx.match(text.strip())
        if m:
            return kind, m.groups()
    return None


def _make(y, m, d) -> date | None:
    y = int(y) if y else 1                         # year 1: printed without a year
    try:
        return date(y + 2000 if 1 < y < 100 else y, int(m), int(d))
    except ValueError:
        return None


def _dates(texts: list[str]) -> list[date | None]:
    """A whole column at once: 02/03 is only readable by looking at the other rows."""
    parts = [_date_parts(t) for t in texts]
    # Day first, unless some date can only be month first.
    month_first = any(p and p[0] == "n" and int(p[1][1]) > 12 for p in parts) and not any(p and p[0] == "n" and int(p[1][0]) > 12 for p in parts)
    out = []
    for p in parts:
        if not p:
            out.append(None)
            continue
        kind, g = p
        out.append(_make(g[2], _MONTHS[g[1][:3].lower()], g[0]) if kind == "dMy" else
                   _make(g[2], _MONTHS[g[0][:3].lower()], g[1]) if kind == "Mdy" else
                   _make(*g) if kind == "ymd" else
                   _make(g[2], g[0], g[1]) if month_first else _make(g[2], g[1], g[0]))
    return out


# ---------------------------------------------------------------- tables

@dataclass
class Rec:
    source: dict                   # the saved table it is in
    idx: int
    cells: dict[int, str]
    name: str
    when: date | None
    extra: bool = False            # a total, or an opening or closing balance: not one of the listed things
    words: set[str] = field(default_factory=set)
    status: Callable[[int, int], str] = lambda r, c: "unchecked"
    saved: dict[int, dict] = field(default_factory=dict)      # an invoice's numbers have their own keys and column names


@dataclass
class View:
    names: dict[int, str]
    kinds: dict[int, str]          # column -> date | number | text
    name_col: int
    date_col: int | None
    rows: list[Rec]
    guide: Guide | None = None
    roles: dict[str, int] = field(default_factory=dict)
    invoice: bool = False


_NAME_COL = re.compile(r"\b(descriptions?|details?|particulars|narration|narrative|items?|names?|transactions?|products?|services?)\b", re.I)
_CODE_COL = re.compile(r"\b(id|no|nos|number|ref|reference|code|sku|phone|account|cheque|check|invoice)\b\.?(?! of\b)|#", re.I)
_PRICE = r"\b(price|rate|cost)\b"
_QTY = r"\b(qty|quantity|units|pieces|pcs)\b"
_TOTAL = r"\b(amount|total|value)\b"
_EDGE_ROW = re.compile(r"\b(opening|closing|brought|carried|b/f|c/f)\b", re.I)


def _invoice(table: dict) -> View | None:
    """An invoice as a list: its items, then its totals and charges as extra rows."""
    names = {0: "Description", 1: "Quantity", 2: "Unit price", 3: "Line total"}
    col_of = {**{n: c for c, n in names.items()}, "Amount": 3}
    rows = []
    for i, r in enumerate(search._invoice_rows(table["item"])):
        saved = {col_of[x["column"]]: x for x in r["values"]}
        # Every tax is printed under its own name, the first one too ("CGST 9%").
        name = table["item"]["table"].get("tax_label") or r["label"] if r["label"] == "Tax" else r["label"]
        rows.append(Rec(table, i, {0: name, **{c: x["value"] for c, x in saved.items()}}, name, None,
                        r["section"] != "Invoice line", set(search._words(name)), saved=saved))
    return View(names, {0: "text", 1: "number", 2: "number", 3: "number"}, 0, None, rows, invoice=True) if rows else None


def view(table: dict) -> View | None:
    """A saved table as a list, or None when it is a statement (names against years) or has no headings."""
    item = table["item"]
    if item["table"].get("kind") != "generic":
        return _invoice(table)
    grid = item["table"]["cells"]
    layout = analyse(grid)
    if not layout.header_rows or period_columns(layout, grid):
        return None
    width = max(map(len, grid))
    # Without the dots that lead the eye across the page.
    grid = [[re.sub(r"(?:\s*\.){2,}(?!\d)", " ", c).strip() for c in r] + [""] * (width - len(r)) for r in grid]
    names = {c: " ".join(filter(None, (grid[h][c] for h in range(layout.header_rows)))) for c in range(width)}
    body = [(i, r) for i, r in enumerate(grid) if i >= layout.header_rows and any(r)]
    if len(body) < 2 or sum(bool(n) for n in names.values()) < 2:
        return None

    kinds = {}
    for c in range(width):
        filled = [r[c] for _, r in body if r[c] and re.search(r"\w", r[c])]
        if not filled:
            continue
        share = lambda ok: sum(map(ok, filled)) >= 0.8 * len(filled)
        kinds[c] = ("date" if share(lambda t: _date_parts(t) is not None) else
                    "number" if share(lambda t: _num(t) is not None) and not _CODE_COL.search(names[c]) else "text")
        if kinds[c] != "text" and not names[c]:
            return None                            # a number nobody named can't be explained to anyone
    texts = [c for c, k in kinds.items() if k == "text"]
    numbers = {c: names[c] for c, k in kinds.items() if k == "number"}
    days = [c for c, k in kinds.items() if k == "date"]
    if not texts or not numbers:
        return None
    letters = lambda c: sum(len(re.findall(r"[^\W\d_]", r[c])) for _, r in body)
    name_col = max(texts, key=lambda c: (bool(_NAME_COL.search(names[c])), letters(c)))
    # A name against plain columns could be any kind of table. Being a list has to show.
    if not days and len(texts) < 2 and not names[name_col]:
        return None
    if not days and len(texts) < 2 and not (any(re.search(_QTY, n, re.I) for n in numbers.values())
                                            or all(re.search(f"{_PRICE}|{_TOTAL}", n, re.I) for n in numbers.values())):
        return None

    status = search.statuses(item, layout)
    when = _dates([r[days[0]] for _, r in body]) if days else [None] * len(body)
    usual = median(sum(bool(r[c]) for c in kinds) for _, r in body)
    rows, after_total = [], False
    for (i, r), day in zip(body, when):
        name, filled = r[name_col], sum(bool(r[c]) for c in kinds)
        total = _is_total_label(name) or not name and filled < usual
        after_total |= total
        extra = total or bool(_EDGE_ROW.search(name)) or after_total and filled < usual
        words = {w for c in kinds if kinds[c] == "text" for w in search._words(r[c])}
        rows.append(Rec(table, i, {c: r[c] for c in kinds}, name, day, extra, words, status))
    guide, roles = guide_for(numbers, bool(days))
    return View({c: names[c] for c in kinds}, kinds, name_col, days[0] if days else None, rows, guide, roles)


def views(tables: list[dict]) -> list[View]:
    """Lists in these tables. A list that runs over several pages of a document is one list."""
    out: dict[tuple, View] = {}
    for t in tables:
        v = view(t)
        if v:
            same = out.setdefault((t["document_id"], tuple(n.lower() for n in v.names.values()), tuple(v.names)), v)
            if same is not v:
                same.rows += v.rows
    return list(out.values())


# ---------------------------------------------------------------- questions

@dataclass
class Ask:
    op: str                        # value | sum | count | average | max | min | when
    col: int | None                # the number column, None to use money in or out, whichever a row has
    sign: int = 0                  # with one signed amount: -1 = only money out, 1 = only money in
    words: list[str] = field(default_factory=list)      # words that must be in the row
    start: date | None = None
    end: date | None = None
    over: float | None = None
    under: float | None = None
    pick: str = ""                 # "last" or "first" of the rows
    unknown: list[str] = field(default_factory=list)
    anchored: bool = False         # it is clearly about this list, not about a report
    role: str = ""
    level: bool = False
    rows: list[Rec] | None = None  # exactly these rows: an invoice's total, tax or charge
    claimed: bool = False          # "I", or a day or month: only a list can be meant, even if it can't answer


_FIRST_PERSON = re.compile(r"\b(i|my|me|mine)\b", re.I)
_OVER = re.compile(r"\b(?:over|above|more than|greater than|at least|exceed(?:ing|s)?|bigger than)\s+[^\d\s]{0,3}\s?(\d[\d,]*(?:\.\d+)?)(?!\d|\s*(?:st|nd|rd|th)\b)", re.I)
_UNDER = re.compile(r"\b(?:under|below|less than|smaller than|at most|cheaper than)\s+[^\d\s]{0,3}\s?(\d[\d,]*(?:\.\d+)?)(?!\d|\s*(?:st|nd|rd|th)\b)", re.I)
_BIG = re.compile(r"\b(most expensive|biggest|largest|highest|maximum|max|greatest|top|most|dearest)\b", re.I)
_SMALL = re.compile(r"\b(least expensive|smallest|lowest|minimum|min|cheapest|least)\b", re.I)
_MEAN = re.compile(r"\b(average|mean|typical)\b", re.I)
_SUM = re.compile(r"\b(in total|altogether|in all|total|sum|add(ed)? up|combined|overall)\b", re.I)
_WHEN = re.compile(r"\b(when|(what|which) (date|day)|on what (date|day))\b", re.I)
_MANY = re.compile(r"\b(how many|number of|count( of)?)\b", re.I)
_TIMES = re.compile(r"\btimes\b", re.I)
_LAST = re.compile(r"\b(last|latest|most recent(ly)?|final|current(ly)?|closing|now)\b", re.I)
_FIRST = re.compile(r"\b(first|earliest|opening)\b", re.I)
_KINDS = re.compile(r"\b(different|distinct|separate|unique|kinds?|types?|lines?(?! (total|amount))|rows?)\b", re.I)
_PAID = re.compile(r"\bhow much (did|were|was)\b(?!.*\b(an?|each|per|one|single)\b).*\bcost\b", re.I)       # for all of them, not for one
_RATE = re.compile(r"\b(rates?|percent(age)?)\b|%", re.I)
_ONE = re.compile(r"\b(each|per|apiece|single)\b|\bhow much (is|does|for|was|did) (an?|one)\b", re.I)
_COSTLY = re.compile(r"\b(expensive|cheap(est|er)?|prices?|priced|costs?|dearest)\b", re.I)

# Ordinary words that say nothing about which row or column is meant.
_PLAIN = frozenset("""
a an the of in on at to for from by with and or is are was were be been being do does did has have had what whats which who whose how
much many where why give show tell list me us my our i we you your their they them it its this that these those there here any all each
please can could would amount value number figure money get got getting go goes going went come came coming make made put take took taken
item items thing things row rows line lines entry entries transaction transactions people person ones one times time
order ordered orders buy bought purchase purchased purchases shop shopping visit visits trip trips use used work worked works working
sell sold charge charged receive received spend spent pay paid cost costs priced price expensive cheap total worth so far just only still
""".split())


def _same_word(a: str, b: str) -> bool:
    stem = lambda w: w[:-3] + "y" if w.endswith("ies") and len(w) > 4 else w[:-2] if re.search(r"(x|ch|sh|ss)es$", w) else \
        w[:-1] if w.endswith("s") and not w.endswith("ss") and len(w) > 3 else w
    return stem(a) == stem(b)


def _in(word: str, words: set[str]) -> bool:
    return any(_same_word(word, w) for w in words)


def _year_for(day: int, month: int, v: View) -> int:
    """The year of "9 March" asked without one: the latest year this list has that month in, else its last."""
    have = [r.when.year for r in v.rows if r.when and r.when.month == month]
    return max(have or [r.when.year for r in v.rows if r.when] or [1])


def _span(q: str, v: View) -> tuple[date | None, date | None, bool, str]:
    """-> (first day, last day, is it one single day, the question without its dates)"""
    first = last = None
    single = False
    d = r"(\d{1,2})(?:st|nd|rd|th)?"
    y = r"(?:,?\s*((?:19|20)\d\d))?"

    def day(dd, mm, yy) -> date | None:
        m = _MONTHS[mm[:3].lower()]
        return _make(yy or _year_for(int(dd), m, v), m, dd)

    m = re.search(rf"\b(?:between|from)\s+{d}(?:\s+(?:of\s+)?{_MONTH})?{y}\s+(?:and|to|until|till)\s+{d}\s+(?:of\s+)?{_MONTH}{y}", q, re.I)
    if m:
        a, ma, ya, b, mb, yb = m.groups()
        return day(a, ma or mb, ya or yb), day(b, mb, yb or ya), False, q[:m.start()] + " " + q[m.end():]
    m = re.search(rf"\b(between|from)\s+{_MONTH}{y}\s+(?:and|to|until|till)\s+{_MONTH}{y}", q, re.I)
    if m:
        _, ma, ya, mb, yb = m.groups()
        return day(1, ma, ya or yb), _month_end(day(1, mb, yb or ya)), False, q[:m.start()] + " " + q[m.end():]
    for rx in (rf"\b(on|after|since|before|until|by|from)?\s*(?:the\s+)?{d}\s+(?:of\s+)?{_MONTH}{y}\b",
               rf"\b(on|after|since|before|until|by|from)?\s*{_MONTH}\s+{d}(?!\d){y}\b"):
        m = re.search(rx, q, re.I)
        if m:
            how, a, b, yy = m.groups()
            dd, mm = (a, b) if a.isdigit() else (b, a)
            at, how = day(dd, mm, yy), (how or "on").lower()
            if at:
                first, last = {"after": (at + timedelta(1), None), "since": (at, None), "from": (at, None),
                               "before": (None, at - timedelta(1)), "until": (None, at), "by": (None, at)}.get(how, (at, at))
                single = how == "on"
            return first, last, single, q[:m.start()] + " " + q[m.end():]
    m = re.search(rf"\b(?:(in|during|for|after|since|before|of)\s+)?{_MONTH}{y}\b", q, re.I)
    if m and (m.group(2).lower() != "may" or m.group(1)):
        how, mm, yy = m.groups()
        at = day(1, mm, yy)
        end = _month_end(at)
        first, last = {"after": (end + timedelta(1), None), "since": (at, None), "before": (None, at - timedelta(1))}.get((how or "").lower(), (at, end))
        return first, last, False, q[:m.start()] + " " + q[m.end():]
    m = re.search(r"\b(?:in|during|for|of)\s+((?:19|20)\d\d)\b", q, re.I)
    if m and v.date_col is not None:
        yy = int(m.group(1))
        return date(yy, 1, 1), date(yy, 12, 31), False, q[:m.start()] + " " + q[m.end():]
    return None, None, False, q


def _month_end(d: date) -> date:
    return (d.replace(day=28) + timedelta(4)).replace(day=1) - timedelta(1)


def _says(question: str, v: View) -> list[str]:
    """The question's words, without the ordinary ones. "Amount" stays when a column is called just that."""
    heads = set() if v.guide else {n.strip().lower() for n in v.names.values()}
    return [w for w in search._words(question) if w not in search._STOP or w in heads]


def _column(words: list[str], v: View) -> tuple[int | None, list[str]]:
    """The number column these words name best, and the words it used up."""
    best: list[tuple[tuple, int, list[str]]] = []
    for c, kind in v.kinds.items():
        if kind != "number":
            continue
        name = [w for w in search._words(v.names[c]) if (w not in search._STOP or w == v.names[c].strip().lower()) and w != "money"]
        used = [w for w in words if _in(w, set(name))]
        if used:
            best.append(((len(used), len(used) / len(name)), c, used))
    best.sort(key=lambda b: b[0], reverse=True)
    if not best or len(best) > 1 and best[0][0] == best[1][0]:
        return None, []
    return best[0][1], best[0][2]


def _by_name(v: View, pattern: str) -> int | None:
    found = [c for c, k in v.kinds.items() if k == "number" and re.search(pattern, v.names[c], re.I)]
    return found[0] if len(found) == 1 else None


def _invoice_total(q: str, v: View) -> list[Rec] | None:
    """The total, tax or charge an invoice question asks for, if it asks about nothing else."""
    if any(rx.search(q) for rx in (_MANY, _BIG, _SMALL, _MEAN, _WHEN, _RATE)):
        return None
    totals = [r for r in v.rows if r.extra]
    kind_of = lambda r: next((k for k in ("subtotal", "tax", "grand_total") if r.saved[3]["key"] == f"total:{k}"), None) or _total_kind(r.name)
    asked = [w for w in search._words(q) if w not in _PLAIN and w not in search._STOP and w not in INVOICE_WORDS]
    if asked:                                      # by its printed name: "discount", "CGST"
        named = [r for r in totals if all(_in(w, r.words) for w in asked)]
        return named if len(named) == 1 else None
    for kind, pattern in INVOICE_LINES:
        if re.search(pattern, q, re.I):
            return [r for r in totals if kind_of(r) == kind]
    return None


def two_ways(question: str, v: View) -> list[tuple[str, str]]:
    """"Items over 50" can mean the price of one or the whole line. -> [(column, the question asked that way)]"""
    price, whole = _by_name(v, _PRICE), _by_name(v, _TOTAL)
    a = read(question, v)
    if v.guide or price is None or whole is None or (a.over is None and a.under is None) or a.unknown or \
            _column(_says(question, v), v)[0] is not None:
        return []
    q = re.sub(r"\b(costs?|costing|priced)\b", " ", question, flags=re.I)
    m = _OVER.search(q) or _UNDER.search(q)
    return [(v.names[c], re.sub(r"\s+", " ", f"{q[:m.start()]} with {v.names[c].lower()} {q[m.start():]}")) for c in (price, whole)] if m else []


def read(question: str, v: View) -> Ask:
    q = re.sub(r"[’']s\b", "", question)
    q = re.sub(r"\b(give|show|tell) me\b", " ", q, flags=re.I)         # not the "me" of "who paid me"
    a = Ask("value", None, anchored=bool(_FIRST_PERSON.search(q)) and v.guide is not None)
    if v.date_col is not None:
        a.start, a.end, single, q = _span(q, v)
    else:
        single = False
    a.anchored |= bool(a.start or a.end) and not (a.start and a.end and (a.end - a.start).days > 300)
    a.claimed = a.anchored
    if v.invoice:
        a.rows = _invoice_total(q, v)
        if a.rows is not None:
            a.op, a.col = "sum", 3
            return a
    for rx, name in ((_OVER, "over"), (_UNDER, "under")):
        m = rx.search(q)
        if m:
            setattr(a, name, _num(m.group(1)))
            q = q[:m.start()] + " " + q[m.end():]

    many, times, big, small = bool(_MANY.search(q)), bool(_TIMES.search(q)), bool(_BIG.search(q)), bool(_SMALL.search(q))
    mean, total, when, costly = bool(_MEAN.search(q)), bool(_SUM.search(q)), bool(_WHEN.search(q)), bool(_COSTLY.search(q)) or v.invoice and bool(_ONE.search(q))
    kinds = many and bool(_KINDS.search(q))
    paid = bool(_PAID.search(q))
    pick = "last" if _LAST.search(q) else "first" if _FIRST.search(q) else ""

    # 1. A line named outright: "closing balance", "total due", "tax".
    plain = re.sub(r"\b(is|was|are|were|the|what|whats|how|much|my|there|of|did|do|does)\b|[?.!]", " ", q, flags=re.I)
    named = [r for r in v.rows if r.extra and r.name and search._words(r.name) == search._words(plain)]
    if named and not (a.start or a.end):
        a.words, a.anchored, a.op = search._words(plain), True, "named"
        a.level = bool(v.guide and re.search(r"balance", plain, re.I))
        a.col = v.roles.get("balance") if a.level else None
        return a

    # 2. Money in, money out or the balance, in the words of this kind of document.
    if v.guide:
        for role, pattern in v.guide.words.items():
            if re.search(pattern, q, re.I):
                a.role = role
                q = re.sub(pattern, " ", q, flags=re.I)
                break
        if a.role:
            a.level = a.role in v.guide.level
            a.anchored |= a.level
            a.col = v.roles.get(a.role)
            if a.col is None:
                a.col, a.sign = v.roles.get("amount"), 1 if a.role == "in" else -1
    for rx in (_BIG, _SMALL, _MEAN, _SUM, _WHEN, _MANY) + ((_KINDS,) if kinds else ()):
        q = rx.sub(" ", q)
    if v.guide or pick and not a.col:
        q = _LAST.sub(" ", _FIRST.sub(" ", q))
    words = list(dict.fromkeys(w for w in search._words(q)))

    # 3. A column by its own name, or by what "price" and "how much" usually mean.
    if a.col is None:
        a.col, used = _column([w for w in words if w in _says(q, v)], v)
        words = [w for w in words if w not in used]
        a.anchored |= bool(used) and len(used) > 1
    # 4. The rest must be in the rows, or be ordinary words, or name a text column ("employees").
    heads = {w for c, k in v.kinds.items() if k != "number" for w in search._words(v.names[c])} | ({"invoice", "bill", "receipt"} if v.invoice else set())
    text = set().union(*(r.words for r in v.rows))
    for w in words:
        if _in(w, text) and w not in search._STOP and not (w in _PLAIN and w in ("item", "order", "one", "total")):
            a.words.append(w)
        elif w not in _PLAIN and not _in(w, heads):
            a.unknown.append(w)
    a.anchored |= bool(a.words)

    if a.col is None and not v.guide:
        qty, price, whole = (_by_name(v, p) for p in (_QTY, _PRICE, _TOTAL))
        numbers = [c for c, k in v.kinds.items() if k == "number"]
        a.col = (qty if not times else None) if many and qty is not None and not costly and a.over is None and a.under is None else \
            whole if (total or paid) and whole is not None else price if costly and price is not None else \
            whole if whole is not None else price if price is not None else numbers[0] if len(numbers) == 1 else None
        counts_things = qty is not None and a.col == qty
    else:
        # "How many hours" adds the hours up. "How many withdrawals" counts them: money is not a "many".
        counts_things = a.col is not None and not v.guide and not costly and a.over is None and a.under is None and \
            not re.search(f"{_PRICE}|{_TOTAL}|pay|salary|fee", v.names[a.col], re.I)

    if kinds and not v.guide:
        a.col, counts_things = None, False
    a.pick = pick
    if when:
        a.op = "when"
    elif many or (a.over is not None or a.under is not None) and re.match(r"\s*(which|what|list|show)\b.*\b(items?|products?|things|rows|lines|ones)\b", question, re.I):
        a.op = "sum" if counts_things and not times else "count"
    elif mean:
        a.op = "average"
    elif big or small:
        a.op = "max" if big else "min"
    elif a.level:
        a.op, a.pick = "value", pick or "last"
    elif total:
        a.op = "sum"
    if v.invoice and a.op == "value" and not a.words and not a.unknown:
        a.unknown = search._words(question)        # "What is the invoice number?" is not the sum of its lines
    if single and a.level:                         # the balance on a day is the last one up to it
        a.start = None
    return a


# ---------------------------------------------------------------- answers

def _fmt(x: float, like: list[str]) -> str:
    places = max((len(t.split(".")[1].rstrip(")% ")) for t in like if re.search(r"\.\d+", t)), default=0)
    return f"{x:,.{places}f}"


def _day(r: Rec, v: View) -> str:
    return r.cells.get(v.date_col, "") if v.date_col is not None else ""


def _amount(r: Rec, a: Ask, v: View) -> tuple[int, float] | None:
    """(column, number) this row brings to the question."""
    cols = [a.col] if a.col is not None else [c for role, c in v.roles.items() if role not in v.guide.level] if v.guide else \
        [c for c in reversed(r.cells) if v.kinds[c] == "number"] if a.op == "named" else []
    if a.words and a.role in ("in", "out") and "amount" not in v.roles:
        cols += [c for role, c in v.roles.items() if role in ("in", "out") and c not in cols]      # "when was my salary paid?"
    for c in cols:
        x = _num(r.cells.get(c, ""))
        if x is not None and (not a.sign or x * a.sign > 0 or a.words and a.op == "when"):
            return c, x if a.level else abs(x) if v.guide else x
    return None


def _fact(r: Rec, c: int, v: View) -> dict:
    t = r.source
    day = _day(r, v)
    return {"label": r.name or "(no name)", "section": day, "column": v.names[c], "value": r.cells[c], "status": r.status(r.idx, c),
            "key": f"{r.idx}:{c}", **{k: x for k, x in r.saved.get(c, {}).items() if k in ("key", "column", "status")}, "year": r.when.year if r.when and r.when.year > 1 else None, "unit": "",
            "document_id": t["document_id"], "document": t["document"], "table_id": t["item"]["id"], "table_index": t["index"],
            "page": t["item"]["page"], "list": True}


def _worked(value: str, text: str, formula: str, facts: list[dict], note: str = "") -> dict:
    return {"op": "list", "value": value, "text": text, "formula": formula, "note": note,
            "provisional": any(f["status"] == "needs_review" for f in facts)}


def answer(a: Ask, v: View, only: set[str] | None = None) -> dict | None:
    """-> {"answers", "calculation"} or None. only: row names chosen for a wider group."""
    inside = lambda r: (a.start is None or r.when and r.when >= a.start) and (a.end is None or r.when and r.when <= a.end)
    fits = lambda r: all(_in(w, r.words) for w in a.words) and (only is None or r.name in only)
    if a.rows is not None:
        rows = a.rows
    elif a.op == "named":
        rows = [r for r in v.rows if r.extra and search._words(r.name) == a.words]
    else:
        rows = [r for r in v.rows if inside(r) and fits(r)]
        listed = [r for r in rows if not r.extra]
        rows = rows if a.level and a.op == "value" else listed or (rows if a.words else [])
    got = [(r, *x) for r in rows if (x := _amount(r, a, v))]
    got = [(r, c, x) for r, c, x in got if (a.over is None or x > a.over) and (a.under is None or x < a.under)]
    if a.op == "count" and a.over is None and a.under is None and a.col is None:
        got = [(r, next(c for c in r.cells if v.kinds[c] == "number"), 0.0) for r in rows]
    if not got:
        return None
    if a.pick and a.op in ("value", "when"):
        if v.date_col is not None and all(r.when for r, *_ in got):
            got.sort(key=lambda g: g[0].when)      # stable: the printed order decides within a day
            if got and v.rows[0].when and v.rows[-1].when and v.rows[0].when > v.rows[-1].when:
                got = [g for d in sorted({r.when for r, *_ in got}) for g in reversed([g for g in got if g[0].when == d])]
        got = [got[-1] if a.pick == "last" else got[0]]
    op = a.op
    if op in ("value", "named") and len(got) > 1:
        if a.level or op == "named" or not (v.guide or re.search(_TOTAL, v.names[got[0][1]], re.I)):
            return None                            # several different numbers, and adding them means nothing
        op = "sum"
    if op == "sum" and (a.level or len(got) > 1 and re.search(_PRICE, v.names[got[0][1]], re.I)):
        return None
    facts = [_fact(r, c, v) for r, c, _ in got[:MAX_FACTS]]
    like, xs = [r.cells[c] for r, c, _ in got], [x for *_, x in got]
    row, col = got[0][0], facts[0]["column"]
    n = f"{len(got)} row{'s' if len(got) != 1 else ''}"
    shown = [_fmt(x, like) for x in xs]
    adding = " + ".join(shown[:12]) + (f" + … ({len(xs)} numbers)" if len(xs) > 12 else "")
    where = lambda r: ", ".join(filter(None, (r.name, _day(r, v))))
    if op == "when":
        if _day(row, v) == "":
            return None
        if len(got) > 1:
            days = ", ".join(_day(r, v) for r, *_ in got[:8])
            return {"answers": facts, "calculation": _worked(_day(got[-1][0], v), f"{len(got)} dates: {days}.", "", facts)}
        return {"answers": facts, "calculation": _worked(_day(row, v), f"{row.name}, {col} {row.cells[got[0][1]]}.", "", facts)}
    if op == "count":
        return {"answers": facts, "calculation": _worked(str(len(got)), f"{n} found.", "", facts)}
    if op in ("max", "min"):
        best = (max if op == "max" else min)(got, key=lambda g: g[2])
        fact = _fact(best[0], best[1], v)
        ties = sum(g[2] == best[2] for g in got) - 1
        return {"answers": [fact], "calculation": _worked(
            _fmt(best[2], [best[0].cells[best[1]]]), f"{'Highest' if op == 'max' else 'Lowest'} {v.names[best[1]].lower()}: {where(best[0])}.",
            f"{'highest' if op == 'max' else 'lowest'} of {n}", [fact], f"{ties} other row{'s have' if ties > 1 else ' has'} the same number." if ties else "")}
    if op == "average":
        return {"answers": facts, "calculation": _worked(_fmt(sum(xs) / len(xs), like), f"Average {col.lower()} over {n}.",
                                                         f"({adding}) / {len(xs)}", facts)}
    if len(got) == 1:
        if a.level and a.end and not a.start and row.when and row.when < a.end:
            return {"answers": facts, "calculation": _worked(facts[0]["value"], f"{col} after the last row before that day: {where(row)}.", "", facts)}
        return {"answers": facts, "calculation": None}
    return {"answers": facts, "calculation": _worked(_fmt(sum(xs), like), f"{col} over {n}.", adding, facts)}


def names_in(a: Ask, v: View) -> list[str]:
    """Row names a wider group ("food") could be made of."""
    inside = lambda r: (a.start is None or r.when and r.when >= a.start) and (a.end is None or r.when and r.when <= a.end)
    return list(dict.fromkeys(r.name for r in v.rows if not r.extra and inside(r) and _amount(r, a, v)
                              and all(_in(w, r.words) for w in a.words)))[:MAX_NAMES]


def summary(v: View) -> list[dict]:
    """The main figures of a list that has a guide."""
    if not v.guide:
        return []
    out = []
    for q, text in (("How much money came in in total?", "Money in"), ("How much did I spend in total?", "Money out"),
                    ("What was my biggest payment?", "Largest payment"), ("What is my current balance?", "Latest balance")):
        r = answer(read(q, v), v)
        if r:
            c, f = r["calculation"], r["answers"][-1]
            out.append({"text": text + (f": {f['label']}, {f['section']}." if text == "Largest payment" else "."), "value": c["value"] if c else f["value"],
                        "formula": "", "note": "", "provisional": any(x["status"] == "needs_review" for x in r["answers"]), "facts": r["answers"]})
    return out


def _self_check() -> None:
    from app.core.search import _table
    bank = view(_table("b", {"kind": "generic", "cells": [
        ["Date", "Description", "Money out", "Money in", "Balance"], ["01/02/2025", "Opening balance", "", "", "100.00"],
        ["03/02/2025", "Bus ticket", "2.50", "", "97.50"], ["03/02/2025", "Refund", "", "10.00", "107.50"],
        ["20/02/2025", "Bus ticket", "3.00", "", "104.50"]]}))
    assert bank and bank.guide and bank.kinds[0] == "date" and bank.name_col == 1 and bank.rows[1].when == date(2025, 2, 3)

    def got(q: str, v: View = bank) -> str | None:
        a = read(q, v)
        r = None if a.unknown else answer(a, v)
        return r and (r["calculation"]["value"] if r["calculation"] else r["answers"][0]["value"])
    for q, want in (("How much did I spend on bus tickets?", "5.50"), ("What was the balance on 3 February?", "107.50"),
                    ("How much did I spend after 10 February?", "3.00"), ("How many bus tickets did I buy?", "2"),
                    ("When did I get the refund?", "03/02/2025"), ("What is my balance?", "104.50"),
                    ("How much did I spend on trains?", None), ("How much did I spend in May?", None), ("What is my credit limit?", None)):
        assert got(q) == want, (q, got(q), read(q, bank))
    assert _dates(["02/13/2025", "03/04/2025"])[1] == date(2025, 3, 4) and _dates(["04/03/2025"])[0] == date(2025, 3, 4)
    # An invoice, read from a scan: its items are a list, and its totals have words of their own.
    bill = view(_table("i", {"kind": "invoice", "line_items": [
        {"description": d, "qty": n, "unit_price": p, "line_total": t} for d, n, p, t in
        (("STAPLER", 3, 16.5, 49.5), ("STICKY NOTES (PACK)", 20, 2.1, 42.0), ("SETUP", None, None, 8.5))],
        "subtotal": 100.0, "tax": 9.0, "tax_label": "CGST 9%", "extras": [{"label": "SGST 9%", "amount": 9.0}, {"label": "DISCOUNT", "amount": 5.0}],
        "grand_total": 113.0}))
    for q, want in {"What do I owe?": "113", "total without tax": "100", "What is the total including tax?": "113", "How much tax was charged?": "18",
                    "What is the CGST?": "9", "What discount did I get?": "5", "How many staplers were bought?": "3", "How much did the sticky notes cost?": "42",
                    "How much is one stapler?": "16.50", "What is the most expensive item?": "16.50", "How many items were bought in total?": "23",
                    "How many different items are on the invoice?": "3", "How much was setup?": "8.50",
                    "How much did the printer cost?": None, "What is the tax rate?": None, "What is the invoice number?": None, "What is the IGST?": None,
                    "What is the total for printers?": None, "When is the payment due?": None}.items():
        a = read(q, bill)
        r = None if a.unknown else answer(a, bill)
        got = r and (r["calculation"] or r["answers"][0])["value"]
        assert got == want, (q, got, want)
    assert answer(read("How many items with line total over 40?", bill), bill)["calculation"]["value"] == "2"
    assert answer(read("What do I owe?", bill), bill)["answers"][0]["key"] == "total:grand_total"
    assert view(_table("y", {"kind": "generic", "cells": [["", "2025", "2024"], ["Revenue", "5", "4"], ["Costs", "3", "2"]]})) is None
    assert _same_word("grocery", "groceries") and _same_word("boxes", "box") and not _same_word("gas", "glass")
    print("records self-check passed")


if __name__ == "__main__":
    _self_check()

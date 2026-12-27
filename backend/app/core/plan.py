"""Work out what a question wants done with the numbers: look one up, or calculate.

Fixed patterns, not a model, so the same question always gets the same treatment and
the model never decides how a sum is done. Anything not clearly a calculation is a
plain lookup, which is the safe default.
Self-check:  python -m app.core.plan
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_CHANGE = re.compile(
    r"\b(gr[eo]w(n|th|s|ing)?|increas(e|es|ed|ing)|decreas(e|es|ed|ing)|declin(e|es|ed|ing)|f[ea]ll(en|s)?|"
    r"drop(s|ped)?|r[io]se(n|s)?|chang(e|es|ed|ing)|differen(ce|t)|shr[aiu]nk|compared?|higher|lower|"
    r"(go|went|gone) (up|down)|(more|less)(?=.*\bthan\b))\b", re.I)
_AVERAGE = re.compile(r"\b(average|mean)\b", re.I)
_EXTREME = re.compile(r"\b(highest|lowest|largest|smallest|biggest|greatest|peak(ed)?|best|worst|most|least|maximum|minimum)\b", re.I)
_LOW = re.compile(r"\b(lowest|smallest|worst|least|minimum)\b", re.I)
_WHICH_YEAR = re.compile(r"\b(which|what) (financial |fiscal )?year\b|\bwhen\b", re.I)
_DOCUMENTS = re.compile(
    r"\b(which|what) (company|document|report|file)\b|"
    r"\b(across|in|for|between|from) (the |my |all |both |each |every |two |all the |both the |the two )*"
    r"(companies|documents|reports|files)\b|\b(each|every) (company|document|report|file)\b", re.I)
_SINCE = re.compile(r"\b(since|from)\b", re.I)

_PART = r"(?:percentage|percent|per cent|%|share|proportion|fraction|part)"
_RATIO = [
    # (pattern with groups x and y, answer as "times" instead of a percentage)
    (re.compile(rf"\b(?P<x>.+?) (?:as|is|was|were|are) (?:a |an |the |what )?{_PART} of (?P<y>.+)", re.I), False),
    (re.compile(rf"\b(?:what|which|how much)? ?{_PART} of (?P<y>.+?) (?:is|was|were|are|went to|went on|goes to|came from|comes from|"
                r"did|does) (?P<x>.+)", re.I), False),
    (re.compile(r"\bratio of (?P<x>.+?) to (?P<y>.+)", re.I), True),
    (re.compile(r"\b(?P<x>[\w ,'’&-]+?)[ -]to[ -](?P<y>[\w ,'’&-]+?) ratio\b", re.I), True),
    (re.compile(r"\b(?P<x>.+?) divided by (?P<y>.+)", re.I), True),
]
_NAMED = [
    (re.compile(r"\bgross (profit )?margin\b", re.I), "gross profit", "revenue", False),
    (re.compile(r"\boperating (profit )?margin\b", re.I), "operating profit", "revenue", False),
    (re.compile(r"\b(net (profit |income )?|profit )margin\b", re.I), "net profit", "revenue", False),
    (re.compile(r"\bcurrent ratio\b", re.I), "total current assets", "total current liabilities", True),
]

# Words that carry no part of the item's name. Trimmed from both ends only: "cost of sales" keeps its "of".
_EDGE = frozenset(
    "a an the of in on at to for from by with and or is are was were be been do does did has have had what whats which who "
    "how much many when where why give show tell me us my our their its it this that there they company companys company's "
    "between since over during than versus vs rate percent percentage per cent year years yoy annual annually paid made "
    "please can you could find calculate as then so".split())
_YEARS = re.compile(r"\b(from|between|in|to|and|since|over|during|than|versus|vs\.?|for|of|by)?\s*(the year |fiscal |FY ?)?"
                    r"(?<!\d)(19|20)\d{2}(?!\d)", re.I)
_YOY = re.compile(r"\byear[- ](over|on)[- ]year\b|\byoy\b|\b(last|previous|prior) year\b|\bover (time|the years)\b", re.I)


@dataclass
class Plan:
    op: str                        # change | average | extreme | ratio | documents
    item: str                      # what to look up (the top number of a ratio)
    bottom: str = ""               # what to divide by
    years: list[int] = field(default_factory=list)
    highest: bool = True
    times: bool = False
    since: bool = False            # one year was named as the start, not the end
    why: bool = False              # asked for a reason, which numbers cannot give


def item_of(text: str, *drop: re.Pattern) -> str:
    """The name of the thing asked about, with the question's own words taken off."""
    for rx in (_YOY, *drop, _YEARS):
        text = rx.sub(" ", text)
    words = re.findall(r"[^\s?!,.;:]+", text)
    while words and words[0].lower().replace("’", "'") in _EDGE:
        words.pop(0)
    while words and words[-1].lower().replace("’", "'") in _EDGE:
        words.pop()
    name = " ".join(words)
    return "sales" if name.lower() in ("sell", "sold") else name      # "how much more did they sell"


def plan(question: str) -> Plan | None:
    """None when the question only asks for a number that is already printed."""
    q = re.sub(r"\s+", " ", question).strip()
    years = sorted({int(y) for y in _YEAR.findall(q)})
    why = bool(re.match(r"why\b", q, re.I))

    if _DOCUMENTS.search(q):
        item = item_of(q, _DOCUMENTS, _CHANGE, _EXTREME)
        return Plan("documents", item, years=years, highest=not _LOW.search(q)) if item else None
    for rx, top, bottom, times in _NAMED:
        if rx.search(q) and not _CHANGE.search(q):
            return Plan("ratio", top, bottom, years, times=times)
    for rx, times in _RATIO:
        m = rx.search(q)
        if m:
            x, y = item_of(m["x"]), item_of(m["y"])
            if x and y:
                return Plan("ratio", x, y, years, times=times)
    if _EXTREME.search(q) and (_WHICH_YEAR.search(q) or len(years) != 1):
        item = item_of(q, _WHICH_YEAR, _EXTREME)
        return Plan("extreme", item, years=years, highest=not _LOW.search(q)) if item else None
    if _AVERAGE.search(q):
        item = item_of(q, _AVERAGE)
        return Plan("average", item, years=years) if item else None
    if _CHANGE.search(q):
        item = item_of(q, _CHANGE)
        return Plan("change", item, years=years, since=len(years) == 1 and bool(_SINCE.search(q)), why=why) if item else None
    return None


_FOLLOW = re.compile(r"^(and|or|so|then|ok|also|what about|how about|same for|for)\b[\s,]*(what about|how about|for|in|the same for)?\b", re.I)
_BEFORE = re.compile(r"\b(the )?(year before( that)?|previous year|prior year|last year)\b", re.I)
_TO_LAST = re.compile(r"\b(vs\.?|versus|than|from|against|over|to|with|on) (the )?(last|previous|prior) year\b|\bup or down\b", re.I)
_FUTURE = re.compile(r"\b(will|forecast|predict(ed|ion)?|next (year|quarter|month)|in the future|going to be|expected to)\b", re.I)


def asks_future(question: str) -> bool:
    return bool(_FUTURE.search(question))


def wants_change(question: str) -> bool:
    return bool(_CHANGE.search(question) or _TO_LAST.search(question))


def item_in(question: str) -> str:
    """What the question is about, whatever it wants done with it."""
    p = plan(question)
    return p.item if p else item_of(question, _TO_LAST)


def follow_up(question: str, previous: str) -> str:
    """"and what about 2024?" -> the previous question, asked about 2024. Otherwise unchanged."""
    q = question.strip()
    lead = _FOLLOW.match(q)
    if not previous or not lead:
        return q
    rest, old_years = q[lead.end():].strip(" ,?."), [int(y) for y in _YEAR.findall(previous)]
    new_years = _YEAR.findall(rest)
    if not new_years and old_years and _BEFORE.search(rest):
        new_years, rest = [str(max(old_years) - 1)], _BEFORE.sub("", rest)
    new, old = item_of(rest), item_in(previous)
    if len(new.split()) > 5 or (not new and not new_years):
        return q                                   # a question of its own that happens to start with "and"
    out = previous
    asks_one = re.match(r"(what (was|were|is|are)|(by )?how much (did|has|have))\b", previous.strip(), re.I)
    if new and asks_one and old and old.lower() in out.lower():
        at = out.lower().index(old.lower())
        out = out[:at] + new + out[at + len(old):]
    elif new:
        out = f"What was {new}" + (f" in {old_years[-1]}?" if old_years and not new_years else "?")
    if new_years:
        kept = _YEARS.sub("", out).strip(" ?.")
        out = f"{kept} in {' and '.join(new_years)}?"
    return re.sub(r"\s+", " ", out)


def printed_as(question: str, item: str, label: str) -> bool:
    """Is what looks like a calculation really the name of a row ("Net change in cash")?"""
    def stems(text: str) -> set[str]:
        return {w[:5] for w in re.findall(r"[a-z]+", text.lower()) if w not in _EDGE}
    signs = {m.group(0).lower()[:5] for rx in (_CHANGE, _AVERAGE, _EXTREME) for m in rx.finditer(question)}
    if re.search(r"\b(margin|ratio)\b", question, re.I):
        signs |= {"margi", "ratio"}
        return bool(signs & stems(label)) and stems(question) - {"ratio", "margi"} <= stems(label) | {"profi", "incom"}
    return bool(signs & stems(label)) and stems(item) <= stems(label)


def _self_check() -> None:
    def got(q):
        p = plan(q)
        return p and (p.op, p.item, p.bottom, p.years)

    for q, want in {
        "What was revenue in 2025?": None,
        "Total assets for both years": None,
        "What is the long term debt in 2025?": None,
        "How much did revenue grow in 2025?": ("change", "revenue", "", [2025]),
        "By what percentage did net profit fall from 2024 to 2025?": ("change", "net profit", "", [2024, 2025]),
        "What was the change in cost of sales between 2023 and 2025?": ("change", "cost of sales", "", [2023, 2025]),
        "Compare inventories in 2024 and 2025": ("change", "inventories", "", [2024, 2025]),
        "What is the year-over-year growth rate of net profit?": ("change", "net profit", "", []),
        "How much higher were sales in 2025 than in 2024?": ("change", "sales", "", [2024, 2025]),
        "What was average revenue?": ("average", "revenue", "", []),
        "Which year had the highest net profit?": ("extreme", "net profit", "", []),
        "When was revenue lowest?": ("extreme", "revenue", "", []),
        "What percentage of revenue was cost of sales in 2025?": ("ratio", "cost of sales", "revenue", [2025]),
        "What is tax as a percentage of revenue in 2024?": ("ratio", "tax", "revenue", [2024]),
        "What was the gross margin in 2025?": ("ratio", "gross profit", "revenue", [2025]),
        "What is the ratio of total liabilities to total equity?": ("ratio", "total liabilities", "total equity", []),
        "Which company had the highest revenue in 2025?": ("documents", "revenue", "", [2025]),
        "Compare net profit across my documents": ("documents", "net profit", "", []),
    }.items():
        assert got(q) == want, (q, got(q))
    assert plan("How much has revenue grown since 2023?").since and not plan("How much did revenue grow in 2025?").since
    assert not plan("When was revenue lowest?").highest and plan("Why did costs rise?").why
    assert plan("How much did it grow?") is None                       # nothing named: not a calculation
    assert printed_as("What was the net change in cash?", "net cash", "Net change in cash")
    assert printed_as("What was the gross margin?", "gross profit", "Gross margin (%)")
    assert not printed_as("How much did debt increase?", "debt", "Increase in payables")

    for q, before, want in (
            ("and what about 2024?", "What was revenue in 2025?", "What was revenue in 2024?"),
            ("How about the previous year?", "What was revenue in 2025?", "What was revenue in 2024?"),
            ("and net profit?", "How much did revenue grow in 2025?", "How much did net profit grow in 2025?"),
            ("what about cash?", "give me a summary", "What was cash?"),
            ("What was revenue?", "What was net profit?", "What was revenue?"),
            ("and what about 2024?", "", "and what about 2024?")):
        assert follow_up(q, before) == want, (q, follow_up(q, before))
    assert asks_future("What will revenue be?") and not asks_future("What was revenue?")
    assert wants_change("sales vs last year") and not wants_change("sales in 2025")
    print("plan self-check passed")


if __name__ == "__main__":
    _self_check()

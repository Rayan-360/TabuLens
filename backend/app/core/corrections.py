"""Apply one reviewer correction to a table. Pure: returns a new table.

Cell keys:  "r:c" (generic)   "line:<i>:<field>" or "total:<field>" or "extra:<i>:amount" (invoice)
Row names:  "r:c" in the name column   "line:<i>:description" or "extra:<i>:label"
Run standalone to self-check:  python -m app.core.corrections
"""

from __future__ import annotations

import copy
import math
import re

from app.core.structurer import parse_number
from app.core.table_reasoner import DASHES, analyse

LINE_FIELDS = ("qty", "unit_price", "line_total")
TOTAL_FIELDS = ("subtotal", "tax", "grand_total")
_AMOUNT = re.compile(r"[-(]?\s*[$₹€£]?\s*[-(]?\s*(\d[\d,]*(\.\d+)?|\.\d+)\s*\)?\s*%?\s*\)?")


def _amount(text: str) -> float:
    """Strict: the whole text must be one amount ('12abc' and '1 2 3' are rejected)."""
    value = parse_number(text) if len(text) <= 40 and _AMOUNT.fullmatch(text) else None
    if value is None or not math.isfinite(value):
        raise ValueError(f'"{text[:40]}" is not a number.')
    return value


def _name(text: str) -> str:
    text = " ".join("".join(ch if ch.isprintable() else " " for ch in text).split())
    if not any(ch.isalnum() for ch in text):
        raise ValueError("A name needs at least one letter or number.")
    return text


def _text(value) -> str:
    if value is None:
        return ""
    return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def apply(original: dict, current: dict, key: str, value: str) -> tuple[dict, dict]:
    """-> (new table, {"key", "where", "old", "new"}). Raises ValueError on a bad key or value.

    A corrected cell counts as fully confident: a person read it. Putting the original
    value back also puts back its original confidence.
    """
    value = value.strip()
    t = copy.deepcopy(current)
    bad_key = ValueError("That cell cannot be corrected.")
    parts = key.split(":")

    if t.get("kind") == "generic":
        if len(parts) != 2 or not all(p.isascii() and p.isdigit() for p in parts):
            raise bad_key
        r, c = map(int, parts)
        cells = t["cells"]
        layout = analyse(original["cells"])        # the original decides what is a number column
        if not (layout.header_rows <= r < len(cells) and c < len(cells[r]) and c in (*layout.numeric_cols, layout.label_col)):
            raise bad_key
        if c == layout.label_col:
            value = _name(value)
        elif value not in DASHES:
            _amount(value)
        old = cells[r][c]
        cells[r][c] = value
        if t.get("confidence"):
            t["confidence"][r][c] = original["confidence"][r][c] if value == original["cells"][r][c] else 1.0
        if c == layout.label_col:
            return t, {"key": key, "where": f"Name of row {r + 1}", "old": old, "new": value}
        label = cells[r][layout.label_col].strip() or f"Row {r + 1}"
        return t, {"key": key, "where": f"{label} · {layout.col_names[c]}", "old": old, "new": value}

    if len(parts) == 3 and parts[0] == "line" and parts[2] in (*LINE_FIELDS, "description") and parts[1].isascii() and parts[1].isdigit():
        i, f = int(parts[1]), parts[2]
        if i >= len(t["line_items"]):
            raise bad_key
        target, before, where = t["line_items"][i], original["line_items"][i], f"Line {i + 1} {f.replace('_', ' ')}"
        where = f"Name of line {i + 1}" if f == "description" else where
        conf_key = "confidence"
    elif len(parts) == 2 and parts[0] == "total" and parts[1] in TOTAL_FIELDS:
        f = parts[1]
        target, before, where = t, original, f.replace("_", " ").capitalize()
        conf_key = "totals_confidence"
    elif len(parts) == 3 and parts[0] == "extra" and parts[2] in ("amount", "label") and parts[1].isascii() and parts[1].isdigit() \
            and int(parts[1]) < len(t.get("extras") or []):
        i, f, conf_key = int(parts[1]), parts[2], "confidence"
        target, before = t["extras"][i], original["extras"][i]
        where = target["label"] if f == "amount" else "Name of a charge"
    else:
        raise bad_key

    old, new = target.get(f), (_name if f in ("description", "label") else _amount)(value)
    target[f] = new
    conf, conf_before = dict(target.get(conf_key) or {}), before.get(conf_key) or {}
    if new == before.get(f):
        conf.pop(f, None)
        if f in conf_before:
            conf[f] = conf_before[f]
    else:
        conf[f] = 1.0
    target[conf_key] = conf
    return t, {"key": key, "where": where, "old": _text(old), "new": _text(new)}


def _self_check() -> None:
    gen = {"kind": "generic", "cells": [["", "2025", "2024"], ["Cash", "1,680", "980"], ["Total", "1,680", "980"]],
           "confidence": [[1, 1, 1], [1, 0.6, 1], [1, 1, 1]]}
    t, log = apply(gen, gen, "1:1", " 1,860 ")
    assert t["cells"][1][1] == "1,860" and t["confidence"][1][1] == 1.0
    assert gen["cells"][1][1] == "1,680" and gen["confidence"][1][1] == 0.6            # original untouched
    assert log == {"key": "1:1", "where": "Cash · 2025", "old": "1,680", "new": "1,860"}, log
    t, _ = apply(gen, t, "1:1", "1,680")
    assert t == gen                                                                    # fully undone

    inv = {"line_items": [{"qty": 2, "unit_price": 95.0, "line_total": 150.0, "confidence": {"unit_price": 0.5}}],
           "subtotal": 150.0}
    t, log = apply(inv, inv, "line:0:unit_price", "75")
    assert t["line_items"][0]["unit_price"] == 75 and (log["old"], log["new"]) == ("95", "75")
    assert t["line_items"][0]["confidence"]["unit_price"] == 1.0
    assert apply(inv, t, "line:0:unit_price", "95")[0]["line_items"][0]["confidence"]["unit_price"] == 0.5
    assert apply(inv, inv, "total:tax", "12.50")[1]["old"] == ""

    # Row names: any text, and undoing one puts everything back.
    t, log = apply(gen, gen, "1:0", "  Cash at\n bank ")
    assert t["cells"][1][0] == "Cash at bank" and log == {"key": "1:0", "where": "Name of row 2", "old": "Cash", "new": "Cash at bank"}, log
    assert apply(gen, t, "1:0", "Cash")[0] == gen
    named = {"line_items": [{"description": "CABIES", "qty": 1, "unit_price": 1.0, "line_total": 1.0, "confidence": {"description": 0.7}}],
             "extras": [{"label": "Discont", "amount": 1.0, "confidence": {"amount": 1.0}}]}
    t, log = apply(named, named, "line:0:description", "CABLES")
    assert t["line_items"][0]["description"] == "CABLES" and log["where"] == "Name of line 1" and log["old"] == "CABIES", log
    assert apply(named, t, "line:0:description", "CABIES")[0]["line_items"] == named["line_items"]
    assert apply(named, named, "extra:0:label", "Discount")[0]["extras"][0]["label"] == "Discount"

    for v in ("(1,250)", "$ 1,250.50", "$(5)", "-3", ".5", "12.5%", "(3.2)%", "—"):
        apply(gen, gen, "1:1", v)
    bad = [(gen, k, "5") for k in ("0:1", "0:0", "9:1", "1:9", "-1:1", "1", "a:b", "line:0:qty", "")]
    bad += [(gen, "1:1", v) for v in ("", "abc", "12abc", "1 2 3", "1e999", "nan", "9" * 50)]
    charged = {**inv, "extras": [{"label": "Discount", "amount": 10.0, "confidence": {"amount": 0.4}}]}
    t, log = apply(charged, charged, "extra:0:amount", "12")
    assert t["extras"][0] == {"label": "Discount", "amount": 12, "confidence": {"amount": 1.0}} and log["where"] == "Discount"
    bad += [(inv, k, "5") for k in ("extra:0:amount", "line:5:qty", "line:5:description", "total:kind", "line:-1:qty", "1:1")]
    bad += [(gen, "1:0", v) for v in ("", " ", "—")]
    for table, k, v in bad:
        try:
            apply(table, table, k, v)
        except ValueError:
            continue
        raise AssertionError(f"accepted {k!r} = {v!r}")
    print("corrections self-check passed")


if __name__ == "__main__":
    _self_check()

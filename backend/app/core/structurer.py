"""Structuring layer: raw OCR grid -> invoice JSON the reasoner understands.

Input  (from tatr_extractor):
  table  = {"cells": [[str]], "confidence": [[float]], ...}
  totals = [[{"text", "confidence", "x0"}, ...], ...]     # lines under the table

Output (what reasoner.py checks):
  {"line_items": [{description, qty, unit_price, line_total, confidence:{...}}],
   "subtotal", "tax", "grand_total", "totals_confidence": {...}}

Pure, stdlib only. Mapping is by header keywords, so column order doesn't matter.
Numbers are kept EXACTLY as read (no correction): catching wrong numbers is the
reasoner's job, not this layer's.

Run standalone to self-check:  python -m app.core.structurer
"""

from __future__ import annotations

import re
from functools import lru_cache

# Header keyword -> field. Checked in order; the first match wins for a column.
_HEADER_KEYS = [
    ("unit_price", ("unit price", "unit cost", "price", "rate")),
    ("line_total", ("amount", "line total", "total", "value")),
    ("qty", ("qty", "quantity", "units", "nos", "no.")),
    ("description", ("description", "item", "product", "particulars", "details", "service")),
]

# "S.No.", "Item No.", "#": counts the lines, so it is neither the quantity nor the description.
_LINE_NO = re.compile(r"\W*(?:(?:s|sl|sr|serial|item|line|product|part)[\s./]*(?:no|nr|num|number)|#)\W*")
_TAX = re.compile(r"tax(?!i|ab)|(?<![a-z])[cisu]?gst(?![a-z])|(?<![a-z])vat(?![a-z])")      # not "taxi", "taxable", "elevator"

# Charges between the subtotal and the grand total, besides the first tax.
_CHARGE = re.compile(r"discount|rebate|coupon|voucher|\bless\b|shipping|delivery|freight|postage|packing|handling|"
                     r"round(?:ing|ed)?[ -]*off|rounding|surcharge|service charge|gratuity|\btip\b", re.I)
_PLAIN = re.compile(r"(?:rs\.?|inr|usd|eur|gbp)?[^A-Za-z/:]*", re.I)        # an amount, not "12 May" or "4/12"
_BLANK = {"", "-", "\u2013", "\u2014"}

_NUM_RE = re.compile(r"-?\d[\d,]*(?:\.\d+)?|-?\.\d+")


@lru_cache(maxsize=65536)            # a question reads every saved number, several times over
def parse_number(text: str) -> float | None:
    """'1,120.00' -> 1120.0, '$ 54.00' -> 54.0, '(12.50)' -> -12.5. None if no number."""
    if not text:
        return None
    t = text.strip().replace("\u2212", "-")        # the longer minus sign many PDFs print
    t = re.sub(r"^(?:\.\s*){2,}|(?:\s*\.){2,}$|…", "", t).strip()            # ". . . . (1,176)" -> "(1,176)"
    # A single leftover leader dot: ". 227,183", ". (1,176)", ".$ 5". A real decimal (".5")
    # has its digit straight after the dot, so it is untouched.
    t = re.sub(r"(?<![\w.])\.(?=\s|[($\u20b9\u20ac\u00a3])", "", t).strip()
    t = re.sub(r"^(?:[$₹€£]|rs\.?|inr|usd)\s*", "", t, flags=re.I)   # "$ (299)" -> "(299)"
    negative = (t.startswith("(") and t.rstrip("%").endswith(")")) or t.startswith(("-", "\u2013")) \
        or bool(re.fullmatch(r"[\d,.]*\d-", t))                               # "100-"
    t = t.replace(" ", "")
    t = re.sub(r"(?:\.{2,}|…+)", "", t)          # leader dots: "Total ..... 1,234"
    m = _NUM_RE.search(t)
    if not m:
        return None
    value = abs(float(m.group().replace(",", "")))
    # Stray marks before the bracket: "_ (0.42)". A footnote ("250 (1)", "Note (3)") is not a minus sign.
    if re.fullmatch(r"[\W_]*\([$₹€£]?", t[:m.start()]) and re.fullmatch(r"\)[\W_]*", t[m.end():]):
        negative = True
    return -value if negative else value


def _is_percent(text: str) -> bool:
    return "%" in text


# ---------------------------------------------------------------- line items

def _map_header(row: list[str]) -> dict[str, int]:
    """Header row -> {field: column index}. Empty if this row isn't a header."""
    roles: dict[str, int] = {}
    for col, cell in enumerate(row):
        cell_l = cell.lower().strip()
        if not cell_l or _LINE_NO.fullmatch(cell_l):
            continue
        for field, keys in _HEADER_KEYS:
            if field in roles:
                continue
            if any(k in cell_l for k in keys):
                roles[field] = col
                break
    # A real header names at least a description and an amount-like column.
    return roles if len(roles) >= 2 else {}


def _fallback_roles(n_cols: int) -> dict[str, int]:
    """No header found: assume the common QTY | DESCRIPTION | UNIT PRICE | AMOUNT order."""
    if n_cols >= 4:
        return {"qty": 0, "description": 1, "unit_price": n_cols - 2, "line_total": n_cols - 1}
    return {}


def is_invoice_table(table: dict) -> bool:
    """True when a header row has invoice columns (qty, unit price, amount)."""
    for row in table.get("cells", [])[:3]:
        roles = _map_header(row)
        if {"qty", "unit_price", "line_total"} <= roles.keys():
            return True
    return False


def structure_line_items(table: dict) -> tuple[list[dict], list[list[dict]]]:
    """Return (line_items, rows_that_look_like_totals as segments, see structure_totals).

    A line item's "boxes" say where its numbers stand on the page, when the table knows.
    """
    cells, conf = table.get("cells", []), table.get("confidence", [])
    boxes = table.get("boxes") or [[None] * len(row) for row in cells]
    if not cells:
        return [], []

    header_idx, roles = None, {}
    for i, row in enumerate(cells[:3]):               # header is in the first rows
        roles = _map_header(row)
        if roles:
            header_idx = i
            break
    if not roles:
        roles = _fallback_roles(len(cells[0]))
    start = 0 if header_idx is None else header_idx + 1

    items, total_rows, after_subtotal = [], [], False
    for row, crow, brow in zip(cells[start:], conf[start:], boxes[start:]):
        def get(field):
            c = roles.get(field)
            return (row[c], crow[c]) if c is not None and c < len(row) else ("", 0.0)

        desc, desc_c = get("description")
        qty_t, qty_c = get("qty")
        price_t, price_c = get("unit_price")
        total_t, total_c = get("line_total")

        # Some tables put Subtotal / Total rows inside the table itself.
        # A row with its own quantity and price is an item, whatever it is called ("Total care plan").
        priced = parse_number(qty_t) is not None and parse_number(price_t) is not None
        if not priced and (_total_kind(desc) or (not desc and _total_kind(" ".join(row)))):
            # The value is the last numeric cell.
            total_rows.append([{"text": t, "confidence": p, "x0": 0, "box": b} for t, p, b in zip(row, crow, brow) if t])
            after_subtotal = after_subtotal or _total_kind(desc or " ".join(row)) == "subtotal"
            continue

        qty, price, total = parse_number(qty_t), parse_number(price_t), parse_number(total_t)
        if qty is None and price is None and total is None:
            continue                                   # blank or text-only row
        flat = qty_t.strip() in _BLANK and price_t.strip() in _BLANK      # a fee with only an amount
        if flat and after_subtotal and desc:           # "Discount", "Delivery" under the subtotal
            c = roles["line_total"]
            total_rows.append([{"text": desc, "confidence": desc_c, "x0": 0, "extra": True},
                               {"text": total_t, "confidence": total_c, "x0": 0, "box": brow[c]}])
            continue

        # A number that should be there but couldn't be read is None with confidence 0.
        # The two a flat fee doesn't print are None with no confidence: nothing is missing.
        conf_of = {"qty": (qty, qty_c), "unit_price": (price, price_c), "line_total": (total, total_c)}
        items.append({
            "description": desc, "qty": qty, "unit_price": price, "line_total": total,
            "confidence": {"description": desc_c, **{f: p if v is not None else 0.0 for f, (v, p) in conf_of.items()
                                                     if not (flat and f != "line_total")}},
            "boxes": {f: brow[roles[f]] for f in ("qty", "unit_price", "line_total")
                      if roles.get(f, len(brow)) < len(brow) and brow[roles[f]]},
        })
    return items, total_rows


# ---------------------------------------------------------------- totals

def _total_kind(label: str) -> str | None:
    l = label.lower().replace(" ", "")
    if not l:
        return None
    if "subtotal" in l:
        return "subtotal"
    if _TAX.search(label.lower()):
        text = label.lower()
        if re.search(r"\bincl|\bafter\b|\bwith\b", text):         # "Total incl. VAT"; "Includes VAT of" adds nothing
            return "grand_total" if "total" in l else None
        if re.search(r"\bexcl|\bbefore\b|\bwithout\b", text):      # "Total before tax"
            return "subtotal" if "total" in l else None
        if re.search(r"\b(no|number|id|reg\w*|invoice)\b", text):  # "VAT No. 12345678"
            return None
        return "tax"
    if any(k in l for k in ("grandtotal", "total", "amountdue", "balancedue")):
        return "grand_total"
    return None


def structure_totals(lines: list[list[dict]]) -> dict:
    """Totals lines -> {"values": {subtotal, tax, grand_total}, "confidence", "boxes", "extras"}.

    A line is: label segment(s) then a value segment. The value is the LAST segment
    that holds a non-percentage number, so 'Sales Tax 10.00% | 20.35' gives tax=20.35.
    extras are the other charges, as printed: a second tax, a discount, delivery.
    """
    values, confs, boxes, extras = {}, {}, {}, []
    first_tax, at_total = "", 0                       # at_total: how many extras stood above the grand total
    charged = False                                   # a tax or charge has come after the grand total
    for line in lines:
        if len(line) < 2:
            continue
        value_seg = next((s for s in reversed(line)
                          if parse_number(s["text"]) is not None and not _is_percent(s["text"])), None)
        if value_seg is None:
            continue
        label = " ".join(s["text"] for s in line if s is not value_seg).strip()
        amount = parse_number(value_seg["text"])
        kind = "extra" if line[0].get("extra") else _total_kind(label)
        if kind is None and _CHARGE.search(label) and _PLAIN.fullmatch(value_seg["text"].strip()):
            kind = "extra"
        if kind is None:
            continue
        if kind == "tax" and "tax" in values or kind == "extra":
            taxes = values.get("tax", 0) + sum(x["amount"] for x in extras if _total_kind(x["label"]) == "tax")
            repeated = (label, amount) in [(first_tax, values.get("tax")), *((x["label"], x["amount"]) for x in extras)]
            if repeated or (kind == "tax" and "total" in label.lower() and abs(amount - taxes) < 0.005):
                continue                              # "Total tax" sums up the taxes above it
            extras.append({"label": label, "amount": amount, "confidence": {"amount": value_seg["confidence"]},
                           "box": value_seg.get("box")})
            charged = charged or "grand_total" in values
            continue
        if kind in values:
            # First match wins (TOTAL before Amount Due), unless something was added after it:
            # "Total 100, Tax 10, Grand total 110".
            if kind != "grand_total" or not charged:
                continue
            if "subtotal" not in values:
                for d in (values, confs, boxes):
                    d["subtotal"] = d["grand_total"]
        values[kind], confs[kind], boxes[kind] = amount, value_seg["confidence"], value_seg.get("box")
        if kind == "tax":
            first_tax = label
            charged = charged or "grand_total" in values
        if kind == "grand_total":
            at_total, charged = len(extras), False
    if "grand_total" in values:                       # what stands under the last total is not part of it
        extras = extras[:at_total]
    return {"values": values, "confidence": confs, "boxes": boxes, "extras": extras, "tax_label": first_tax}


# ---------------------------------------------------------------- public API

def _once(items: list[dict], total_rows: list, lines: list) -> tuple[list[dict], list, list]:
    """Keep one reading of a row that is both in the table and in the lines read below it.

    The detected table can end inside a row. The table's reading is kept, unless that row
    was cut off and the full line below turns out to be a total or a charge.
    """
    def span(boxes):
        boxes = [b for b in boxes if b]
        return (min(b[1] for b in boxes), max(b[3] for b in boxes)) if boxes else None

    rows = [(x, span(x["boxes"].values())) for x in items] + [(x, span(s.get("box") for s in x)) for x in total_rows]
    dropped, kept = set(), []
    for line in lines:
        at = span(s.get("box") for s in line)
        twin = next(((x, s) for x, s in rows if at and s and id(x) not in dropped
                     and min(at[1], s[1]) - max(at[0], s[0]) > (s[1] - s[0]) / 2), None)
        if twin:
            x, s = twin
            label = " ".join(seg["text"] for seg in line[:-1])
            if s[1] - s[0] > 0.7 * (at[1] - at[0]) or not (_total_kind(label) or _CHARGE.search(label)):
                continue
            dropped.add(id(x))
        kept.append(line)
    return [x for x in items if id(x) not in dropped], [x for x in total_rows if id(x) not in dropped], kept


def structure_invoice(table: dict, totals_lines: list[list[dict]]) -> dict:
    items, total_rows, totals_lines = _once(*structure_line_items(table), totals_lines)
    totals = structure_totals(total_rows + totals_lines)                    # totals inside the table count too

    out = {"line_items": items, **totals["values"], "tax_label": totals["tax_label"], "extras": totals["extras"], "totals_confidence": totals["confidence"]}
    # Where each number stands, under the same keys that corrections use.
    places = {f"line:{i}:{f}": b for i, item in enumerate(items) for f, b in item.pop("boxes").items()}
    places.update((f"total:{f}", b) for f, b in totals["boxes"].items() if b)
    places.update((f"extra:{i}:amount", b) for i, x in enumerate(out["extras"]) for b in [x.pop("box")] if b)
    out["boxes"] = places
    return out


def _self_check() -> None:
    table = {
        "cells": [["QTY", "DESCRIPTION", "UNIT PRICE", "AMOUNT"],
                  ["6", "OFFICE CHAIR", "120.00", "720.00"],
                  ["2", "MONITOR ARM", "95.00", "150.00"]],
        "confidence": [[1, 1, 1, 1], [1, 1, 0.9, 1], [1, 1, 1, 0.8]],
    }
    totals = [
        [{"text": "SUBTOTAL", "confidence": 1, "x0": 0}, {"text": "1,120.00", "confidence": 1, "x0": 9}],
        [{"text": "SALES TAX 7.50%", "confidence": 1, "x0": 0}, {"text": "84.00", "confidence": 1, "x0": 9}],
        [{"text": "TOTAL", "confidence": 1, "x0": 0}, {"text": "1,204.00", "confidence": 0.95, "x0": 9, "box": [5, 6, 7, 8]}],
    ]
    table["boxes"] = [[None] * 4, [None] * 4, [[1, 2, 3, 4], None, None, None]]
    inv = structure_invoice(table, totals)
    assert [i["qty"] for i in inv["line_items"]] == [6, 2]
    assert inv["line_items"][1]["line_total"] == 150.0
    assert inv["line_items"][0]["confidence"]["unit_price"] == 0.9
    assert (inv["subtotal"], inv["tax"], inv["grand_total"]) == (1120.0, 84.0, 1204.0)
    assert inv["boxes"] == {"line:1:qty": [1, 2, 3, 4], "total:grand_total": [5, 6, 7, 8]}, inv["boxes"]
    assert parse_number("(12.50)") == -12.5 and parse_number("$ 54.00") == 54.0
    assert parse_number("$ (299)") == -299 and parse_number("$(1,205)") == -1205
    assert parse_number("_ (0.42)") == -0.42 and parse_number("*** _ ($1,205)") == -1205
    assert parse_number("250 (1)") == 250 and parse_number("(1) 250") == 1 and parse_number("Note (3)") == 3
    assert parse_number("-45") == -45 and parse_number("(3.2)%") == -3.2
    assert parse_number(". . . . . (1,176)") == -1176 and parse_number(". . . $ (7.3)") == -7.3
    assert parse_number(". 227,183") == 227183 and parse_number(". (1,176)") == -1176
    assert parse_number(". $ 396,421") == 396421 and parse_number(".$(5)") == -5
    assert parse_number("Total . 1,234") == 1234 and parse_number("Rs. 500") == 500
    assert parse_number("0.5") == 0.5 and parse_number("$ .75") == 0.75 and parse_number("(.30)") == -0.3
    assert parse_number(".5") == 0.5 and parse_number("(16,238 )") == -16238
    assert parse_number("\u221250") == -50 and parse_number("$ \u22121,205") == -1205 and parse_number("\u20133.2%") == -3.2
    assert parse_number("1,100-") == -1100 and parse_number("2024-25") == 2024 and parse_number("5 -") == 5

    def lines(head, *rows):
        cells = [head, *rows]
        assert is_invoice_table({"cells": cells})
        return structure_invoice({"cells": cells, "confidence": [[1.0] * len(head) for _ in cells]}, [])
    # Words that only contain "tax", "vat" or "total" are ordinary items; real totals rows still count.
    inv = lines(["Description", "Qty", "Unit price", "Amount"], ["Taxi fare", "2", "15.00", "30.00"],
                ["Elevator service", "1", "200.00", "200.00"], ["Renovation", "", "", "50.00"],
                ["Total care plan", "1", "20.00", "20.00"], ["Subtotal", "", "", "300.00"], ["SalesTax 10%", "", "", "30.00"],
                ["Total", "4", "", "330.00"])
    assert [i["line_total"] for i in inv["line_items"]] == [30, 200, 50, 20], inv
    assert (inv["subtotal"], inv["tax"], inv["grand_total"]) == (300, 30, 330), inv
    assert [_total_kind(x) for x in ("VAT 20%", "CGST @9%", "Taxes", "Taxable value", "Kingston")] == ["tax", "tax", "tax", None, None]
    # A flat fee has no quantity; under the subtotal it is another charge. What can't be read is None, not 0.
    head = ["Description", "Qty", "Unit price", "Amount"]
    inv = lines(head, ["Desk", "2", "50.00", "100.00"], ["Delivery", "", "-", "15.00"], ["Lamp", "x", "5.00", "5.00"],
                ["Subtotal", "", "", "120.00"], ["Discount", "", "", "10.00"], ["CGST 9%", "", "", "9.90"], ["SGST 9%", "", "", "9.90"],
                ["Total tax", "", "", "19.80"], ["Total", "", "", "129.80"])
    fee, lamp = inv["line_items"][1:]
    assert (fee["qty"], fee["unit_price"], fee["line_total"]) == (None, None, 15) and set(fee["confidence"]) == {"description", "line_total"}
    assert lamp["qty"] is None and lamp["confidence"]["qty"] == 0
    assert [(x["label"], x["amount"]) for x in inv["extras"]] == [("Discount", 10), ("SGST 9%", 9.9)] and inv["tax"] == 9.9, inv
    # "Total" before the tax is the subtotal. Lines under the last total, and "VAT No.", are not charges.
    inv = lines(head, ["Desk", "2", "50.00", "100.00"], ["Total", "", "", "100.00"], ["VAT No. 1234", "", "", "5678"], ["VAT", "", "", "20.00"],
                ["Grand total", "", "", "120.00"], ["Shipping", "", "", "3.00"])
    assert (inv["subtotal"], inv["tax"], inv["grand_total"], len(inv["extras"])) == (100, 20, 120, 0), inv
    assert [_total_kind(x) for x in ("Total incl. VAT", "Total before tax", "Includes VAT of", "Total VAT")] == ["grand_total", "subtotal", None, "tax"]
    # The table's edge can fall inside a row, which is then read twice: whole (a fee) or cut off (the subtotal).
    def edge(last, last_box, first_label, first_value):
        cells = [head, ["Desk", "2", "50.00", "100.00"], last]
        boxes = [[None] * 4, [[0, 10, 9, 26]] * 4, [last_box if c else None for c in last]]
        below = [[{"text": first_label, "confidence": 1, "x0": 0, "box": [0, 40, 9, 56]}, {"text": first_value, "confidence": 1, "x0": 0, "box": [9, 40, 19, 56]}],
                 [{"text": "Total", "confidence": 1, "x0": 0, "box": [0, 70, 9, 86]}, {"text": "125.00", "confidence": 1, "x0": 0, "box": [9, 70, 19, 86]}]]
        return structure_invoice({"cells": cells, "confidence": [[1.0] * 4] * 3, "boxes": boxes}, below)
    inv = edge(["Delivery", "", "", "25.00"], [0, 40, 9, 56], "Delivery", "25.00")
    assert len(inv["line_items"]) == 2 and inv["extras"] == [] and inv["grand_total"] == 125, inv
    inv = edge(["", "", "CHIHT", "100.00"], [0, 40, 9, 47], "Subtotal", "400.00")
    assert len(inv["line_items"]) == 1 and inv["subtotal"] == 400, inv
    # A line number is not the quantity.
    for no in ("S.No.", "Sl. No", "Item No.", "#"):
        got = lines([no, "Description", "Qty", "Rate", "Amount"], ["7", "Desk", "2", "50.00", "100.00"])["line_items"][0]
        assert (got["description"], got["qty"]) == ("Desk", 2), (no, got)
    print("structurer self-check passed")


if __name__ == "__main__":
    _self_check()

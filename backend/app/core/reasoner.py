"""FinancialReasoner — the trust layer.

Pure, stdlib-only. Takes an extracted invoice table (plain dict parsed from
JSON) and validates its arithmetic. This is TabuLens's actual contribution:
extraction can be done by anything (a vision LLM, DETR+TrOCR); this is what
makes the output *trustworthy*.

Three checks, each run only when all its numbers were read:
  1. line:     qty * unit_price == line_total      (per row; a flat fee has neither)
  2. subtotal: sum(line_total)  == subtotal
  3. total:    subtotal + tax + other charges - discounts == grand_total
               (the line totals stand in for a subtotal that isn't printed)

Root cause: a wrong line total is reported as the root cause. The subtotal and
total checks compare against the *extracted* numbers as shown, so a line error
is not double-reported as a downstream subtotal/total error.

Run standalone to self-check:  python -m app.core.reasoner
"""

from __future__ import annotations

import math
import re

EPS = 0.005              # half a cent: anything larger is a real difference, not float noise
_LESS = re.compile(r"discount|rebate|coupon|voucher|\bless\b", re.I)      # printed as "10.00", but taken off


def _money_eq(a: float, b: float) -> bool:
    # An exact half cent may be rounded either way: 0.5 x 0.03 is printed as 0.01 or 0.02.
    return abs(a - b) < EPS + 1e-6


def _cents(value: float) -> float:
    return math.copysign(math.floor(abs(value) * 100 + 0.5 + 1e-6) / 100, value) if value else 0.0


def takes_off(label: str) -> bool:
    return bool(_LESS.search(label or ""))


def _effect(label: str, amount: float) -> float:
    return -abs(amount) if takes_off(label) else amount


def validate(table: dict) -> dict:
    """Check an extracted invoice. Nothing is checked with a number that is missing.

    -> {"status": "ok" | "error",
        "issues": [{location, kind, expected, actual, message, keys}],
        "checks": [{location, kind, rule, ok, key, uses}]}       every check that could be run

    table: {"line_items": [{description, qty, unit_price, line_total}], "subtotal", "tax",
            "extras": [{"label", "amount"}], "grand_total"}. Any number may be None: not printed, or not read.
    `key` and `uses` name the total and the numbers behind it, as in corrections.py.
    """
    issues: list[dict] = []
    checks: list[dict] = []
    items = table.get("line_items") or []

    def check(location: str, kind: str, rule: str, key: str, uses: list[str], exact: float, actual: float, message: str):
        ok = _money_eq(exact, actual)
        checks.append({"location": location, "kind": kind, "rule": rule, "ok": ok, "key": key, "uses": uses})
        if not ok:
            expected = _cents(exact)
            issues.append({"location": location, "kind": kind, "expected": expected, "actual": actual,
                           "message": message.format(expected=expected), "keys": [*uses, key]})

    # 1. quantity x unit price. A flat fee prints neither.
    for i, row in enumerate(items):
        qty, price, total = row.get("qty"), row.get("unit_price"), row.get("line_total")
        if None not in (qty, price, total):
            name = str(row.get("description") or "?").replace("{", "(").replace("}", ")")
            check(f"line_items[{i}]", "line", "quantity × unit price", f"line:{i}:line_total",
                  [f"line:{i}:qty", f"line:{i}:unit_price"], qty * price, total,
                  f"Line {i + 1} ({name}): {qty} × {price} = {{expected}}, but was read as {total}.")

    # 2. the lines add up to the subtotal
    totals = [r.get("line_total") for r in items]
    line_keys = [f"line:{i}:line_total" for i in range(len(items))]
    lines = None
    if items and None not in totals:
        lines = sum(t if r.get("qty") is not None or r.get("unit_price") is not None else _effect(r.get("description"), t)
                    for r, t in zip(items, totals))
    subtotal = table.get("subtotal")
    if subtotal is not None and lines is not None:
        check("subtotal", "subtotal", "sum of the line totals", "total:subtotal", line_keys, lines, subtotal,
              f"Subtotal should equal the sum of line totals ({{expected:,.2f}}), but was read as {subtotal:,.2f}.")

    # 3. subtotal (or the lines, when none is printed) + tax + other charges = grand total
    grand, tax, extras = table.get("grand_total"), table.get("tax"), table.get("extras") or []
    base = subtotal if subtotal is not None else lines
    if grand is not None and base is not None and all(x.get("amount") is not None for x in extras):
        start = "subtotal" if subtotal is not None else "sum of the line totals"
        uses = ["total:subtotal"] if subtotal is not None else list(line_keys)
        other = sum(_effect(x["label"], x["amount"]) for x in extras)
        parts, rule = f"{_cents(base):,.2f}", start
        # With no subtotal, the prices may already include the tax: then it is only printed for information.
        included = subtotal is None and tax and _money_eq(base + other, grand)
        if tax is not None and not included:
            uses.append("total:tax")
            parts, rule = f"{parts} + {tax:,.2f}", f"{rule} + tax"
        for i, x in enumerate(extras):
            uses.append(f"extra:{i}:amount")
            sign, amount = ("-", abs(x["amount"])) if _effect(x["label"], x["amount"]) < 0 else ("+", x["amount"])
            parts += f" {sign} {amount:,.2f}"
        if extras:
            rule += " and the other charges"
        elif rule == "subtotal":
            rule = "equals the subtotal"
        exact = base + other + (0 if included else tax or 0)
        named = f"the {start}{' + tax' if 'total:tax' in uses else ''}"
        check("grand_total", "total", rule, "total:grand_total", uses, exact, grand,
              f"Grand total should equal {named}{' and the other charges' if extras else ''} "
              + (f"({parts} = {{expected:,.2f}})" if len(uses) > 1 and parts != f"{_cents(base):,.2f}" else "({expected:,.2f})")
              + f", but was read as {grand:,.2f}.")

    return {"status": "error" if issues else "ok", "issues": issues, "checks": checks}


def _self_check() -> None:
    clean = {
        "line_items": [
            {"description": "A", "qty": 3, "unit_price": 16.50, "line_total": 49.50},
            {"description": "B", "qty": 2, "unit_price": 10.00, "line_total": 20.00},
        ],
        "subtotal": 69.50, "tax": 6.95, "grand_total": 76.45,
    }
    assert validate(clean)["status"] == "ok", "clean invoice should pass"

    # line 1 total wrong (should be 49.50); downstream subtotal/total stay
    # consistent with the shown wrong value, so only the line is flagged.
    bad = {
        "line_items": [
            {"description": "A", "qty": 3, "unit_price": 16.50, "line_total": 45.50},
            {"description": "B", "qty": 2, "unit_price": 10.00, "line_total": 20.00},
        ],
        "subtotal": 65.50, "tax": 6.55, "grand_total": 72.05,
    }
    res = validate(bad)
    locs = [i["location"] for i in res["issues"]]
    assert res["status"] == "error" and locs == ["line_items[0]"], f"got {res}"

    def run(lines, **totals):
        v = validate({"line_items": [dict(zip(("description", "qty", "unit_price", "line_total"), l)) for l in lines], **totals})
        return [i["location"] for i in v["issues"]], [c["location"] for c in v["checks"]]
    desk, fee = ("Desk", 2, 50.0, 100.0), ("Delivery", None, None, 15.0)
    # A total without a subtotal is checked against the lines.
    assert run([desk], grand_total=999.0) == (["grand_total"], ["line_items[0]", "grand_total"])
    assert run([desk], grand_total=100.0)[0] == run([desk], tax=10.0, grand_total=110.0)[0] == []
    assert run([desk], tax=16.67, grand_total=100.0)[0] == []                        # the prices include the tax
    # Flat fees, discounts (printed with or without a minus) and a second tax.
    assert run([desk, fee], subtotal=115.0) == ([], ["line_items[0]", "subtotal"])
    for amount in (10.0, -10.0):
        assert run([desk], subtotal=100.0, extras=[{"label": "Discount", "amount": amount}], grand_total=90.0)[0] == []
        assert run([desk, ("Discount", None, None, amount)], grand_total=90.0)[0] == []
    assert run([desk], subtotal=100.0, tax=9.0, extras=[{"label": "SGST", "amount": 9.0}], grand_total=118.0)[0] == []
    assert run([desk], subtotal=100.0, tax=9.0, extras=[{"label": "SGST", "amount": 9.0}], grand_total=109.0)[0] == ["grand_total"]
    # A number that is missing proves nothing, and fails nothing.
    assert run([("Desk", None, 50.0, 100.0), ("Lamp", 1, 5.0, None)], subtotal=105.0, grand_total=105.0) == ([], ["grand_total"])
    # Half a cent may be rounded either way, but a whole cent is still an error.
    for total, wrong in ((0.01, []), (0.02, []), (0.03, ["line_items[0]"]), (0.0, ["line_items[0]"])):
        assert run([("Nails", 0.5, 0.03, total)])[0] == wrong, total

    print("OK — clean passes; error flags:", locs)
    for i in res["issues"]:
        print("  -", i["message"])


if __name__ == "__main__":
    _self_check()

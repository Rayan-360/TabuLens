"""Human-in-the-loop: decide whether a person needs to look at a table, and why.

States (design: "human-in-the-loop verification is triggered for low-confidence
or failed validation cases"):
  verified      - every check passed and every number was read confidently
  needs_review  - a check failed, some numbers were read with low confidence, or the text is very small
  unverified    - nothing to check against (no totals); a person should glance at it

The result is returned with the extraction immediately; the review happens later,
whenever a person gets to it, so it never blocks the pipeline.

Pure, stdlib only.
"""

from __future__ import annotations

from app.core.structurer import parse_number

LOW_CONFIDENCE = 0.98    # below this, a number is worth a human look
# Chosen on 300 practice tables with our own reader, which is sure of itself even when wrong:
# 0.98 marks 20 of its 72 wrong numbers and 1.7% of the right ones (0.85: 10 and 0.2%).
MAX_LISTED = 5           # cells named in a reason; the rest are counted


def _low_confidence_cells(table: dict) -> list[dict]:
    """Numbers read with low confidence: [{"where", "value", "confidence"}]."""
    out = []
    if table.get("kind") == "generic":
        cells, conf = table.get("cells", []), table.get("confidence") or []
        for r, row in enumerate(cells):
            for c, text in enumerate(row):
                try:
                    p = float(conf[r][c])
                except (IndexError, TypeError, ValueError):
                    continue
                if p < LOW_CONFIDENCE and any(ch.isdigit() for ch in text) and parse_number(text) is not None:
                    label = (row[0] if row else "").strip() or f"row {r + 1}"
                    out.append({"where": f"{label} (column {c + 1})", "row": r, "col": c,
                                "value": text, "confidence": round(p, 2)})
        return out

    for i, item in enumerate(table.get("line_items", [])):
        for field in ("qty", "unit_price", "line_total"):
            p = (item.get("confidence") or {}).get(field)
            if p is not None and p < LOW_CONFIDENCE:
                out.append({"where": f"line {i + 1} {field.replace('_', ' ')}", "row": i, "field": field,
                            "value": item.get(field), "confidence": round(p, 2)})
    for i, x in enumerate(table.get("extras") or []):
        p = (x.get("confidence") or {}).get("amount", 1.0)
        if p < LOW_CONFIDENCE:
            out.append({"where": x["label"], "row": i, "field": "extra", "value": x["amount"], "confidence": round(p, 2)})
    for field, p in (table.get("totals_confidence") or {}).items():
        if p < LOW_CONFIDENCE:
            out.append({"where": field.replace("_", " "), "field": field,
                        "value": table.get(field), "confidence": round(p, 2)})
    return out


def assess(table: dict, validation: dict) -> dict:
    """-> {"state", "reasons": [str], "low_confidence": [...]}"""
    reasons = []
    issues = validation.get("issues", [])
    if issues:
        reasons.append(f"{len(issues)} arithmetic check{'s' if len(issues) > 1 else ''} failed.")

    if table.get("small_text"):
        reasons.append("The text in this picture is very small, so many numbers may be wrong. Try a larger picture.")

    low = _low_confidence_cells(table)
    if low:
        named = ", ".join(f"{x['where']} = {'not read' if x['value'] is None else x['value']} ({x['confidence']:.0%})" for x in low[:MAX_LISTED])
        more = f" and {len(low) - MAX_LISTED} more" if len(low) > MAX_LISTED else ""
        reasons.append(f"{len(low)} number{'s were' if len(low) > 1 else ' was'} read with low confidence: {named}{more}.")

    if reasons:
        state = "needs_review"
    elif table.get("kind") == "generic" and not validation.get("checks"):
        state = "unverified"
        reasons.append("This table has no totals, so its numbers could not be checked. Compare it with the source.")
    elif table.get("kind") != "generic" and not table.get("line_items"):
        state = "unverified"
        reasons.append("No line items were found to check.")
    elif table.get("kind") != "generic" and not validation.get("checks"):
        state = "unverified"
        reasons.append("Nothing on this invoice could be checked. Compare it with the source.")
    else:
        state = "verified"
    return {"state": state, "reasons": reasons, "low_confidence": low}


def _self_check() -> None:
    gen = {"kind": "generic", "cells": [["", "2025"], ["Cash", "1,250"], ["Total", "1,250"]],
           "confidence": [[1, 1], [1, 0.6], [1, 1]]}
    a = assess(gen, {"issues": [], "checks": [{"ok": True}]})
    assert a["state"] == "needs_review" and a["low_confidence"][0]["where"].startswith("Cash"), a
    gen["confidence"][1][1] = 0.99
    assert assess(gen, {"issues": [], "checks": [{"ok": True}]})["state"] == "verified"
    assert assess(gen, {"issues": [], "checks": []})["state"] == "unverified"
    assert assess(gen, {"issues": [{"x": 1}], "checks": [{"ok": False}]})["state"] == "needs_review"
    small = assess({**gen, "small_text": True}, {"issues": [], "checks": [{"ok": True}]})
    assert small["state"] == "needs_review" and "very small" in small["reasons"][0]
    inv = {"line_items": [{"qty": 2, "unit_price": 5, "line_total": 10,
                           "confidence": {"qty": 1, "unit_price": 0.5, "line_total": 1}}],
           "totals_confidence": {"grand_total": 0.99}}
    a = assess(inv, {"issues": []})
    assert a["state"] == "needs_review" and "line 1 unit price" in a["reasons"][0], a
    flat = {"line_items": [{"qty": None, "unit_price": None, "line_total": 10, "confidence": {"line_total": 1}}]}
    assert assess(flat, {"issues": [], "checks": []})["state"] == "unverified"
    assert assess({**flat, "extras": [{"label": "Discount", "amount": 1.0, "confidence": {"amount": 0.3}}]},
                  {"issues": [], "checks": [{"ok": True}]})["low_confidence"][0]["field"] == "extra"
    print("review self-check passed")


if __name__ == "__main__":
    _self_check()

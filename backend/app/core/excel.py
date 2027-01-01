"""One document as an Excel file: a summary, the key figures, and a sheet for each table.

Numbers are real numbers, shown as printed (decimals, brackets, currency sign, %). Anything that is
not clearly one amount stays text, so nothing is guessed. The colours say what needs a look.
Written with the standard library: an .xlsx file is a zip of small XML files.
Self-check:  python -m app.core.excel
"""

from __future__ import annotations

import io
import re
import zipfile
from xml.sax.saxutils import escape, quoteattr

from app.core.corrections import _AMOUNT, LINE_FIELDS
from app.core.structurer import parse_number

FILLS = {"fail": "FFF4B6B0", "warn": "FFFFE69A", "fixed": "FFBFDDF7", "head": "FFE7E7E7"}
_BAD_XML = re.compile("[^\t\n\r\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _amount(text: str) -> tuple[float, str] | None:
    """'$ (1,250.50)' -> (-1250.5, its Excel format). None when the text is not clearly one amount."""
    t = re.sub(r"^(?:\.\s*)+(?=[^\d.])|(?:\s*\.)+$", "", text.strip().replace("\u2212", "-")).strip()     # leader dots
    value = parse_number(t) if _AMOUNT.fullmatch(t) and t.count("(") == t.count(")") else None
    if value is None or sum(ch.isdigit() for ch in t) > 15:          # Excel keeps 15 digits
        return None
    decimals = len(re.sub(r"\D", "", t.partition(".")[2]))
    shown = ("#,##0" if "," in t else "0") + ("." + "0" * decimals if decimals else "")
    sign = re.search(r"[$₹€£]", t)
    if sign:
        shown = f'"{sign.group()}"{shown}'
    if "%" in t:
        value, shown = value / 100, shown + "%"
    return value, f"{shown};({shown})" if "(" in t else shown


def _table_rows(item: dict) -> tuple[list[list], int]:
    """([[(value, format, correction key), ...], ...], heading rows) for a generic table or an invoice."""
    t = item["table"]
    if t.get("kind") == "generic":
        layout = item["validation"].get("layout") or {"header_rows": 0, "numeric_cols": []}
        rows = []
        for r, row in enumerate(t["cells"]):
            number = [_amount(x) if r >= layout["header_rows"] and c in layout["numeric_cols"] else None for c, x in enumerate(row)]
            rows.append([(*(n or (x, None)), f"{r}:{c}") for c, (x, n) in enumerate(zip(row, number))])
        return rows, layout["header_rows"]

    def cell(value, key):
        return value, "#,##0.00" if value is not None and not key.endswith(":qty") else None, key
    rows = [[(h, None, "") for h in ("Description", "Quantity", "Unit price", "Line total")]]
    for i, line in enumerate(t["line_items"]):
        rows.append([(line["description"], None, f"line:{i}:description"), *(cell(line[f], f"line:{i}:{f}") for f in LINE_FIELDS)])
    totals = [("Subtotal", "", t.get("subtotal"), "total:subtotal"), ("Tax", "", t.get("tax"), "total:tax"),
              *((x["label"], f"extra:{i}:label", x["amount"], f"extra:{i}:amount") for i, x in enumerate(t.get("extras") or [])),
              ("Grand total", "", t.get("grand_total"), "total:grand_total")]
    rows += [[(name, None, name_key), (None, None, ""), (None, None, ""), cell(v, key)] for name, name_key, v, key in totals]
    return rows, 1


def _marks(item: dict) -> dict[str, str]:
    """{correction key: colour}. A failed check wins over a correction, which wins over hard to read."""
    generic = item["table"].get("kind") == "generic"
    out = {}
    for x in item["review"]["low_confidence"]:
        row, field = x.get("row"), x.get("field")
        out[f"{row}:{x.get('col')}" if generic else f"extra:{row}:amount" if field == "extra"
            else f"total:{field}" if row is None else f"line:{row}:{field}"] = "warn"
    out.update({x["key"]: "fixed" for x in item["corrections"]})
    for x in item["validation"]["issues"]:
        line = re.fullmatch(r"line_items\[(\d+)\]", x["location"])
        out[f"{x.get('row')}:{x.get('col')}" if generic else f"line:{line[1]}:line_total" if line else f"total:{x['location']}"] = "fail"
    return out


def _column(c: int) -> str:
    return (_column(c // 26 - 1) if c >= 26 else "") + chr(65 + c % 26)


def _write(sheets: list[tuple[str, list[list[tuple]], int]]) -> bytes:
    """sheets: [(name, rows of (value, format, fill), heading rows)]"""
    styles: dict[tuple, int] = {(None, None): 0}
    formats: dict[str, int] = {}
    pages = []
    for _, rows, head in sheets:
        body, widths = [], {}
        for r, row in enumerate(rows):
            cells = []
            for c, (value, fmt, fill) in enumerate(row):
                fill = "head" if r < head else fill
                if (value is None or value == "") and not fill:
                    continue
                if fmt:
                    formats.setdefault(fmt, 164 + len(formats))
                at = f'r="{_column(c)}{r + 1}" s="{styles.setdefault((fmt, fill), len(styles))}"'
                if isinstance(value, (int, float)):
                    cells.append(f"<c {at}><v>{value!r}</v></c>")
                    widths[c] = max(widths.get(c, 8), len(f"{value:,.2f}") + 3)
                else:                                                # as text, so it can never run as a formula
                    text = _BAD_XML.sub("", str(value or ""))
                    cells.append(f'<c {at} t="inlineStr"><is><t xml:space="preserve">{escape(text)}</t></is></c>')
                    widths[c] = max(widths.get(c, 8), min(len(text) + 2, 60))
            body.append(f'<row r="{r + 1}">{"".join(cells)}</row>')
        cols = "".join(f'<col min="{c + 1}" max="{c + 1}" width="{w}" customWidth="1"/>' for c, w in sorted(widths.items()))
        pane = f'<pane ySplit="{head}" topLeftCell="A{head + 1}" activePane="bottomLeft" state="frozen"/>' if head else ""
        pages.append(f'<worksheet xmlns="{_MAIN}"><sheetViews><sheetView workbookViewId="0">{pane}</sheetView></sheetViews>'
                     f'{f"<cols>{cols}</cols>" if cols else ""}<sheetData>{"".join(body)}</sheetData></worksheet>')

    fills = list(FILLS)
    style = (f'<styleSheet xmlns="{_MAIN}">'
             + (f'<numFmts count="{len(formats)}">' + "".join(f"<numFmt numFmtId=\"{i}\" formatCode={quoteattr(f)}/>" for f, i in formats.items())
                + "</numFmts>" if formats else "")
             + '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
             + f'<fills count="{len(fills) + 2}"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
             + "".join(f'<fill><patternFill patternType="solid"><fgColor rgb="{FILLS[f]}"/></patternFill></fill>' for f in fills)
             + '</fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs>'
             + f'<cellXfs count="{len(styles)}">'
             + "".join(f'<xf numFmtId="{formats.get(fmt, 0)}" fontId="{int(fill == "head")}" fillId="{fills.index(fill) + 2 if fill else 0}" '
                       'borderId="0" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1"/>' for fmt, fill in styles)
             + "</cellXfs></styleSheet>")
    numbered = list(enumerate((name for name, *_ in sheets), 1))
    files = {
        "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{_TYPE}.sheet.main+xml"/>'
            f'<Override PartName="/xl/styles.xml" ContentType="{_TYPE}.styles+xml"/>'
            + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{_TYPE}.worksheet+xml"/>' for i, _ in numbered) + "</Types>",
        "_rels/.rels": f'<Relationships xmlns="{_RELS}"><Relationship Id="rId1" Type="{_DOC}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<workbook xmlns="{_MAIN}" xmlns:r="{_DOC}"><sheets>'
            + "".join(f'<sheet name={quoteattr(n)} sheetId="{i}" r:id="rId{i}"/>' for i, n in numbered) + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{_RELS}">'
            + "".join(f'<Relationship Id="rId{i}" Type="{_DOC}/worksheet" Target="worksheets/sheet{i}.xml"/>' for i, _ in numbered)
            + f'<Relationship Id="rId{len(sheets) + 1}" Type="{_DOC}/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": style,
        **{f"xl/worksheets/sheet{i}.xml": page for i, page in enumerate(pages, 1)},
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' + text)
    return out.getvalue()


_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_DOC = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_RELS = "http://schemas.openxmlformats.org/package/2006/relationships"
_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml"


def build(tables: list[dict], figures: list[dict]) -> bytes:
    """tables: one document's, from store.all_tables(); figures: from overview.build()."""
    def plain(*values, fill=None):
        return [(v, None, fill) for v in values]

    look, sheets = [], []
    summary = [plain("Table", "Page", "Failed checks", "Hard to read", "Unusual", "Corrected", "Signed off")]
    for t in tables:
        item = t["item"]
        name = f"{'Table' if item['table'].get('kind') == 'generic' else 'Invoice'} {t['index'] + 1}"
        issues, low, odd = item["validation"]["issues"], item["review"]["low_confidence"], item["analytics"]["anomalies"]
        summary.append(plain(name, item["page"], len(issues), len(low), len(odd), len(item["corrections"]), "Yes" if item["reviewed"] else "No"))
        look += [plain(name, "Check fails", x["message"]) for x in issues]
        look += [plain(name, "Hard to read", f"{x['where']}: {'not read' if x['value'] is None else x['value']}") for x in low]
        look += [plain(name, "Unusual", x["message"]) for x in odd]
        look += [plain(name, "Corrected", f"{x['where']}: {x['from'] or 'nothing'} changed to {x['to']}") for x in item["corrections"]]
        rows, head = _table_rows(item)
        marks = _marks(item)
        sheets.append((name, [[(v, fmt, marks.get(key)) for v, fmt, key in row] for row in rows], head))
    summary += [[], plain("Document", tables[0]["document"] if tables else ""), [],
                [("Red", None, "fail"), ("A check fails at this number", None, None)],
                [("Yellow", None, "warn"), ("Hard to read, or from a table that needs review: compare it with the document", None, None)],
                [("Blue", None, "fixed"), ("Corrected by a person", None, None)],
                plain("A misread number can still pass. Compare important ones with the document.")]
    extra = [("To look at", [plain("Table", "What", "Details"), *look], 1)] if look else []
    if figures:
        years = sorted({p["year"] for f in figures for p in f["points"]})
        rows = [plain("Figure", *map(str, years))]
        for f in figures:
            by = {p["year"]: p for p in f["points"]}
            rows.append([(f["name"], None, None), *(
                (*(_amount(by[y]["value"]) or (by[y]["value"], None)), "warn" if by[y]["status"] == "needs_review" else None)
                if y in by else (None, None, None) for y in years)])
        extra.append(("Key figures", rows, 1))
    return _write([("Summary", summary, 1), *extra, *sheets])


def _self_check() -> None:
    import copy
    from xml.etree import ElementTree

    from app.core import overview
    from app.core.search import _table
    from app.core.table_reasoner import _BALANCE_SHEET

    for text, want in {"1,250": (1250, "#,##0"), "$ (1,250.50)": (-1250.5, '"$"#,##0.00;("$"#,##0.00)'), "12.5%": (0.125, "0.0%"),
                       ". 227,183": (227183, "#,##0"), ".5": (0.5, "0.0"), "-3": (-3, "0"), "\u22123": (-3, "0"), "2024": (2024, "0"),
                       "250 (1)": None, "(5": None, "—": None, "": None, "12 May": None, "=1+1": None, "9" * 16: None}.items():
        assert _amount(text) == want, (text, _amount(text))
    assert [_column(c) for c in (0, 25, 26, 701, 702)] == ["A", "Z", "AA", "ZZ", "AAA"]

    cells = copy.deepcopy(_BALANCE_SHEET)
    cells[4][1] = "1,680"                                             # one digit pair swapped: its total fails
    cells[2][0] = "=HYPERLINK(1) <&\x00"
    invoice = {"line_items": [{"description": "Desk", "qty": 2, "unit_price": 5.0, "line_total": 12.0, "confidence": {"qty": 0.3}},
                              {"description": "Fee", "qty": None, "unit_price": None, "line_total": 5.0}],
               "subtotal": 17.0, "tax": None, "grand_total": 16.0, "extras": [{"label": "Discount", "amount": 1.0}]}
    tables = [_table("a <b>.pdf", {"kind": "generic", "cells": cells}, 0), _table("a <b>.pdf", invoice, 1)]
    for t in tables:
        t["item"]["corrections"] = []
    tables[1]["item"]["corrections"] = [{"key": "extra:0:amount", "where": "Discount", "from": "2", "to": "1"}]
    assert _marks(tables[1]["item"]) == {"line:0:qty": "warn", "extra:0:amount": "fixed", "line:0:line_total": "fail"}, _marks(tables[1]["item"])
    with zipfile.ZipFile(io.BytesIO(build(tables, overview.build(tables)["figures"]))) as z:
        parts = {n: ElementTree.fromstring(z.read(n)) for n in z.namelist()}       # every part is valid XML
    ns = {"m": _MAIN}
    assert [s.get("name") for s in parts["xl/workbook.xml"].iter(f"{{{_MAIN}}}sheet")] == [
        "Summary", "To look at", "Key figures", "Table 1", "Invoice 2"]
    sheet = {c.get("r"): c for c in parts["xl/worksheets/sheet4.xml"].iter(f"{{{_MAIN}}}c")}
    assert sheet["B5"].find("m:v", ns).text == "1680.0" and sheet["A3"].find(".//m:t", ns).text == "=HYPERLINK(1) <&"
    assert not any(list(p.iter(f"{{{_MAIN}}}f")) for p in parts.values())          # no formulas at all
    assert build([], [])
    print("excel self-check passed")


if __name__ == "__main__":
    _self_check()

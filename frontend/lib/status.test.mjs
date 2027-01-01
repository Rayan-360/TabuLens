// Run from frontend/ (Node 22.18+ reads the TypeScript directly):  node --test lib/status.test.mjs
import assert from "node:assert/strict";
import { test } from "node:test";
import { cellLabel, changeText, coverageText, findings, isShaded, nameState, pageMarks, signOffText, tableState } from "./status.ts";

const item = (table, validation, extra = {}) => ({
  id: "t", version: 1, page: 1, table, reviewed: false, reviewed_at: null, corrections: [],
  review: { state: "verified", reasons: [], low_confidence: [] },
  analytics: { anomalies: [], insights: [] }, ...extra,
  validation: { status: validation.issues?.length ? "error" : "ok", issues: [], ...validation },
});

const CELLS = [["", "2025", "2024"], ["Cash", "10", "20"], ["Stock", "30", "40"], ["Total", "40", "60"],
  ["Other items", "", ""], ["Staff", "7", "6"]];
const layout = { header_rows: 1, label_col: 0, numeric_cols: [1, 2],
  row_kinds: { 1: "detail", 2: "detail", 3: "total", 4: "section", 5: "detail" } };
const pass = (col) => ({ row: 3, col, rule: "sum of the 2 rows above", ok: true, inputs: [1, 2] });
const generic = (validation, extra) => item({ kind: "generic", cells: CELLS, confidence: [] }, { layout, ...validation }, extra);

test("coverage counts totals and the rows they used, and nothing else", () => {
  const s = tableState(generic({ checks: [pass(1), pass(2)] }));
  assert.deepEqual(s.coverage, { covered: 6, unchecked: 2, total: 8 });    // Staff is in no check
  assert.equal(coverageText(s), "6 of 8 numbers add up. 2 not checked.");
  assert.equal(s.cells.get("5:1").covered, false);
  assert.ok(!s.cells.has("4:1") && !s.cells.has("0:1"));                   // sections and headings are not numbers
  assert.deepEqual(s.cells.get("3:1").proofs, [{ rule: "sum of the 2 rows above", uses: ["1:1", "2:1"] }]);
  assert.deepEqual(s.cells.get("1:1").usedBy, [{ key: "3:1", rule: "sum of the 2 rows above" }]);
  assert.equal(s.cells.get("1:1").where, "Cash · 2025");
});

test("a number in two passing checks is counted once", () => {
  const twice = { row: 5, col: 1, rule: "another rule", ok: true, inputs: [1] };
  assert.equal(tableState(generic({ checks: [pass(1), twice] })).coverage.covered, 4);
});

test("a failed check covers nothing and never invents the rows it used", () => {
  const s = tableState(generic({
    checks: [{ row: 3, col: 1, rule: "sum", ok: false }, pass(2)],
    issues: [{ location: "cell[3][1]", row: 3, col: 1, kind: "total", expected: 41, actual: 40, message: "Should be 41." }],
  }));
  assert.deepEqual(s.coverage, { covered: 3, unchecked: 4, total: 8 });    // the failed total is neither
  assert.ok(!isShaded(s, "3:1") && isShaded(s, "1:1"));
  assert.match(cellLabel(s.cells.get("3:1")), /a check fails here$/);
  assert.equal(s.failed, 1);
  assert.deepEqual(s.cells.get("3:1").failed, ["Should be 41."]);
  assert.deepEqual(s.cells.get("3:1").proofs, []);
  assert.deepEqual(s.cells.get("1:1").usedBy, []);
});

test("a number can be in a passing check and a failed one; both are kept", () => {
  const c = tableState(generic({
    checks: [pass(1), { row: 3, col: 1, rule: "identity", ok: false }],
    issues: [{ location: "cell[3][1]", row: 3, col: 1, kind: "identity", expected: 1, actual: 2, message: "No match." }],
  })).cells.get("3:1");
  assert.ok(c.covered && c.failed.length === 1);
  assert.match(cellLabel(c), /a check fails here.*, adds up/);
});

test("a passing check with no recorded rows covers only its own number", () => {
  const s = tableState(generic({ checks: [{ row: 3, col: 1, rule: "Assets = Liabilities + Equity", ok: true }] }));
  assert.equal(s.coverage.covered, 1);
  assert.equal(s.cells.get("3:1").proofs[0].uses, null);
});

test("the percentage check is not shown as a total of its last row", () => {
  const c = tableState(generic({ checks: [{ row: 5, col: 1, rule: "percentages add up to 100", ok: true }] })).cells.get("5:1");
  assert.ok(c.covered && c.proofs.length === 0 && c.usedBy.length === 1);
});

test("no checks, no numbers and missing data are three different statements", () => {
  assert.equal(coverageText(tableState(generic({ checks: [] }))),
    "No checks could be run. Compare the numbers with the source.");
  assert.equal(coverageText({ coverage: { covered: 0, total: 0 }, checksRun: false }), "No numbers were read.");
  assert.equal(coverageText(tableState(generic({}))), "Passing-check count unavailable.");
  assert.equal(coverageText(tableState(generic({ checks: [pass(1)], layout: undefined }))), "Passing-check count unavailable.");
  assert.equal(coverageText({ coverage: { covered: 4, unchecked: 0, total: 4 }, checksRun: true }), "4 of 4 numbers add up.");
});

test("problems are listed once: failures, then hard to read, then unusual", () => {
  const s = tableState(generic({
    checks: [pass(2)],
    issues: [{ location: "cell[3][1]", row: 3, col: 1, kind: "total", expected: 1, actual: 2, message: "Fails.", suspect: "'Cash' was hard to read" }],
  }, {
    review: { state: "needs_review", reasons: ["1 arithmetic check failed."], low_confidence: [{ where: "x", value: "10", confidence: 0.6, row: 1, col: 1 }] },
    analytics: { insights: [], anomalies: [{ kind: "jump", message: "Big jump.", row: 2, col: 1, other_col: 2 }] },
    corrections: [{ key: "2:2", where: "Stock", from: "41", to: "40" }],
  }));
  assert.deepEqual(s.problems.map((p) => [p.kind, p.key]), [["failed", "3:1"], ["low", "1:1"], ["unusual", "2:1"]]);
  assert.equal(s.problems[0].text, "Fails. 'Cash' was hard to read.");
  assert.equal(s.problems[1].text, "Cash · 2025 was read as 10. Compare it with the source.");
  assert.equal(s.cells.get("2:2").original, "41");
  assert.match(cellLabel(s.cells.get("2:2")), /corrected from 41/);
});

test("a failure without a place in the table is still listed", () => {
  const s = tableState(generic({ checks: [], issues: [{ location: "col[9]", row: 99, col: 9, kind: "percent", expected: 100, actual: 90, message: "Adds up to 90%." }] }));
  assert.deepEqual(s.problems, [{ id: "failed-0", kind: "failed", key: null, text: "Adds up to 90%." }]);
});

const line = (over = {}) => ({ description: "Desk", qty: 2, unit_price: 5, line_total: 10, ...over });

const lineCheck = (i, ok = true) => ({ location: `line_items[${i}]`, key: `line:${i}:line_total`, uses: [`line:${i}:qty`, `line:${i}:unit_price`], rule: "quantity × unit price", ok });
const totalCheck = (location, uses, rule, ok = true) => ({ location, key: `total:${location}`, uses, rule, ok });

test("invoice: the numbers of passing checks are covered, also a discount and a flat fee", () => {
  const fee = line({ description: "Delivery", qty: null, unit_price: null, line_total: 5 });
  const s = tableState(item({ kind: "invoice", line_items: [line(), fee], subtotal: 15, tax: 1.5, extras: [{ label: "Discount", amount: 2 }], grand_total: 14.5 },
    { checks: [lineCheck(0), totalCheck("subtotal", ["line:0:line_total", "line:1:line_total"], "sum of the line totals"),
      totalCheck("grand_total", ["total:subtotal", "total:tax", "extra:0:amount"], "subtotal + tax and the other charges")] }));
  assert.deepEqual(s.coverage, { covered: 8, unchecked: 0, total: 8 });                  // the fee's quantity and price are not printed
  assert.deepEqual(s.cells.get("extra:0:amount").usedBy.map((u) => u.key), ["total:grand_total"]);
  assert.equal(s.cells.get("extra:0:amount").where, "Discount");
  assert.equal(s.cells.get("line:0:qty").where, "Desk · Quantity");
});

test("invoice: a failed line leaves its inputs uncovered but not its subtotal", () => {
  const s = tableState(item({ kind: "invoice", line_items: [line({ line_total: 12 })], subtotal: 12, grand_total: 12 },
    { checks: [lineCheck(0, false), totalCheck("subtotal", ["line:0:line_total"], "sum of the line totals"), totalCheck("grand_total", ["total:subtotal"], "equals the subtotal")],
      issues: [{ location: "line_items[0]", kind: "line", expected: 10, actual: 12, message: "Line 1." }] }));
  assert.equal(s.cells.get("line:0:qty").covered, false);
  assert.ok(s.cells.get("line:0:line_total").covered && s.cells.get("line:0:line_total").failed.length === 1);
  assert.equal(s.cells.get("total:tax").value, "");                        // a missing tax is not "0"
  assert.deepEqual(s.cells.get("total:grand_total").proofs, [{ rule: "equals the subtotal", uses: ["total:subtotal"] }]);
  assert.deepEqual(s.coverage, { covered: 3, unchecked: 2, total: 5 });
});

test("invoice: numbers that could not be read prove nothing", () => {
  const unread = line({ qty: null, line_total: null, confidence: { qty: 0, unit_price: 1, line_total: 0 } });
  const s = tableState(item({ kind: "invoice", line_items: [unread], extras: [{ label: "Discount", amount: 2 }], grand_total: 10 }, { checks: [] }, {
    review: { state: "needs_review", reasons: [], low_confidence: [
      { where: "line 1 qty", value: null, confidence: 0, row: 0, field: "qty" }, { where: "Discount", value: 2, confidence: 0.5, row: 0, field: "extra" }] },
  }));
  assert.equal(s.checksRun, false);
  assert.equal(s.coverage.covered, 0);
  assert.equal(s.problems[0].text, "Desk · Quantity could not be read. Compare it with the source.");
  assert.equal(s.problems[1].key, "extra:0:amount");
});

test("words: never 'verified', and sign-off never hides failures", () => {
  const none = { failed: 0, low_confidence: 0, unusual: 0, corrections: 0, checks_run: true };
  assert.deepEqual(findings(none), [{ tone: "plain", text: "No problems detected" }]);
  assert.deepEqual(findings({ ...none, checks_run: false }).map((f) => f.text), ["No checks could be run"]);
  assert.deepEqual(findings({ failed: 1, low_confidence: 2, unusual: 1, corrections: 1, checks_run: true }).map((f) => f.text),
    ["1 check fails", "2 numbers hard to read", "1 unusual value", "1 correction"]);
  assert.equal(signOffText({ reviewed: false, failed: 2 }), "Not signed off");
  assert.equal(signOffText({ reviewed: true, failed: 0 }), "Signed off");
  assert.equal(signOffText({ reviewed: true, failed: 2 }), "Signed off with 2 failed checks");
});

test("a correction reports what changed", () => {
  const s = (failed, covered) => ({ failed, cells: new Map(), coverage: { covered, total: 8 } });
  assert.equal(changeText(s(1, 3), s(0, 6)), "Before, 1 check fails. Now, no checks fail. Numbers that add up: 3 before, 6 now.");
  assert.equal(changeText(s(2, 3), s(2, 3)), "Still, 2 checks fail.");
});

test("a failing check that disappears is not reported as fixed", () => {
  const failing = tableState(generic({ checks: [{ row: 3, col: 1, rule: "sum", ok: false }], issues: [{ row: 3, col: 1, message: "wrong" }] }));
  const removed = tableState(generic({ checks: [] }));
  const fixed = tableState(generic({ checks: [pass(1)] }));
  assert.match(changeText(failing, removed), /A check that failed can no longer be run\. That doesn’t mean the problem is fixed\./);
  assert.doesNotMatch(changeText(failing, fixed), /no longer be run/);
});

test("very small text is a warning about the whole table, after the failed checks", () => {
  const t = generic({ checks: [pass(1)], issues: [] });
  assert.equal(tableState(t).problems.length, 0);
  t.table = { ...t.table, small_text: true };
  const [p] = tableState(t).problems;
  assert.ok(p.key === null && p.kind === "low" && p.text.includes("very small"));
});

test("a likely fix points at the misread number, an unsure one only lists what to check", () => {
  const validation = { checks: [], issues: [{ row: 3, col: 1, location: "cell[3][1]", kind: "total", message: "Total should be 40." }] };
  const fix = { issue: 0, key: "1:1", from: "10", to: "1.0", likely: true };
  let s = tableState(generic(validation, { suggestions: [fix] }));
  assert.equal(s.problems[0].key, "1:1");
  assert.ok(s.problems[0].text.endsWith("It would pass if Cash · 2025 were 1.0, not 10."));
  assert.equal(s.cells.get("1:1").fix, "1.0");
  assert.deepEqual(s.cells.get("3:1").causes, [fix]);
  s = tableState(generic(validation, { suggestions: [{ ...fix, likely: false }] }));
  assert.equal(s.problems[0].key, "3:1");
  assert.equal(s.cells.get("1:1").fix, null);
  assert.equal(s.cells.get("3:1").causes.length, 1);
  assert.equal(tableState(generic(validation)).cells.get("3:1").causes.length, 0);      // saved before suggestions
});

test("the page outlines what fails, what to compare, and the selection with the rows it adds", () => {
  const boxes = Object.fromEntries(["1:1", "2:1", "3:1", "3:2", "1:2"].map((k) => [k, [0.1, 0.1, 0.2, 0.2]]));
  const t = generic({ checks: [pass(2)], issues: [{ row: 3, col: 1, location: "cell[3][1]", kind: "total", message: "Wrong." }] },
    { suggestions: [{ issue: 0, key: "1:1", from: "10", to: "1.0", likely: true }] });
  const marks = (selected) => Object.fromEntries(pageMarks(t, tableState(t), selected).map((m) => [m.key, `${m.tone}${m.selected ? "*" : ""}`]));
  assert.deepEqual(marks(null), {});                                       // saved before positions were kept
  t.table = { ...t.table, boxes };
  assert.deepEqual(marks(null), { "1:1": "fix", "3:1": "fail" });
  assert.deepEqual(marks("3:2"), { "1:1": "fix", "3:1": "fail", "3:2": "null*", "1:2": "used" });
  assert.equal(marks("3:1")["3:1"], "fail*");
});

test("a row's name can be opened and corrected, but is never counted as a number", () => {
  const t = generic({ checks: [pass(1)] }, { corrections: [{ key: "1:0", where: "Name of row 2", from: "Cush", to: "Cash" }] });
  assert.deepEqual([nameState(t, "1:0").value, nameState(t, "1:0").original], ["Cash", "Cush"]);
  assert.equal(nameState(t, "1:1"), undefined);
  assert.equal(nameState(t, "9:0"), undefined);
  assert.ok(!tableState(t).cells.has("1:0"));
  const bill = item({ line_items: [{ description: "Desk", qty: 1, unit_price: 1, line_total: 1 }], extras: [{ label: "Discount", amount: 1 }] }, {});
  assert.deepEqual(["line:0:description", "extra:0:label"].map((k) => nameState(bill, k).value), ["Desk", "Discount"]);
  assert.equal(nameState(bill, "line:0:qty"), undefined);
});

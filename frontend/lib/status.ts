// The one place that turns a table from the API into what the interface says about it.
// Every screen uses it, so no two screens can describe the same table differently.
// Tests: node --test lib/status.test.mjs
//
// Three separate facts, never merged into one badge:
//   checks    what the arithmetic found
//   coverage  how many extracted numbers are recorded in a PASSING check
//   sign-off  a person's decision, which never erases the other two
//
// Coverage counts passing checks only. The server does not record which numbers a
// failed check used, so counting "numbers in any check" would be a guess. For the few
// passing checks that record no rows (Assets = Liabilities + Equity, totals across a
// row), only the total itself is counted. The count can be too low, never too high.

import type { InvoiceTable, Item, Suggestion, TableSummary } from "./types";

export type Tone = "fail" | "warn" | "plain";

/** A passing check this number is the total of. `uses` is null when no rows are recorded. */
export interface Proof { rule: string; uses: string[] | null }

export interface CellState {
  key: string;
  where: string;                // "Inventories · 2025"
  value: string;                // "" when nothing was read
  covered: boolean;             // recorded in a passing check
  failed: string[];             // failed checks reported at this number
  causes: Suggestion[];         // misreadings that would explain them, best first
  fix: string | null;           // a likely better reading of this number
  low: number | null;           // reading confidence (0-1) when it is low
  unusual: string[];
  original: string | null;      // the value as first read, when a person changed it
  proofs: Proof[];
  usedBy: { key: string; rule: string }[];
}

export interface Problem {
  id: string;
  kind: "failed" | "low" | "unusual";
  key: string | null;           // the number to open; null when it has no place in the table
  text: string;
}

export interface TableState {
  cells: Map<string, CellState>;
  /** null when the record does not contain enough to count: never guess. */
  coverage: { covered: number; total: number } | null;
  failed: number;
  checksRun: boolean;
  problems: Problem[];          // failures first, then hard to read, then unusual
}

export const LINE_FIELDS = ["qty", "unit_price", "line_total"] as const;
export const TOTAL_FIELDS = ["subtotal", "tax", "grand_total"] as const;
const FIELD_NAMES: Record<string, string> = {
  qty: "Quantity", unit_price: "Unit price", line_total: "Line total",
  subtotal: "Subtotal", tax: "Tax", grand_total: "Grand total",
};

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const tidy = (s: string) => s.replace(/(?:\s*\.){2,}/g, " ").replace(/\s+/g, " ").trim();
const MONTH = /\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b/i;
const isNumber = (s: string) => /\d/.test(s) && !MONTH.test(s);

function blank(key: string, where: string, value: string): CellState {
  return { key, where, value, covered: false, failed: [], causes: [], fix: null, low: null, unusual: [], original: null, proofs: [], usedBy: [] };
}

/** Failures, hard-to-read numbers and unusual values, each listed once. */
function finish(item: Item, cells: Map<string, CellState>, coverage: TableState["coverage"], checksRun: boolean,
  failures: { key: string | null; text: string }[], low: { key: string; confidence: number }[],
  unusual: { key: string | null; text: string }[]): TableState {
  for (const c of item.corrections) {
    const cell = cells.get(c.key);
    if (cell) cell.original = c.from;
  }
  const problems: Problem[] = [];
  failures.forEach((f, i) => {
    if (f.key) cells.get(f.key)?.failed.push(f.text);
    problems.push({ id: `failed-${i}`, kind: "failed", ...f });
  });
  for (const l of low) {
    const cell = cells.get(l.key);
    if (cell) cell.low = l.confidence;
    const read = cell?.value ? ` was read as ${cell.value}` : " could not be read";
    problems.push({ id: `low-${l.key}`, kind: "low", key: l.key,
      text: `${cell?.where ?? "A number"}${read} (${Math.round(l.confidence * 100)}% reading confidence).` });
  }
  unusual.forEach((u, i) => {
    if (u.key) cells.get(u.key)?.unusual.push(u.text);
    problems.push({ id: `unusual-${i}`, kind: "unusual", ...u });
  });
  return { cells, coverage, failed: failures.length, checksRun, problems };
}

function genericState(item: Item): TableState {
  const table = item.table;
  if (table.kind !== "generic") throw new Error("not a generic table");
  const { layout, checks, issues } = item.validation;
  const cells = new Map<string, CellState>();
  const keyOf = (row?: number, col?: number) => {
    const key = `${row}:${col}`;
    return row != null && col != null && cells.has(key) ? key : null;
  };
  if (layout) {
    const heads = table.cells.slice(0, layout.header_rows);
    for (const [r, kind] of Object.entries(layout.row_kinds)) {
      if (kind === "section") continue;
      const row = table.cells[Number(r)];
      if (!row) continue;
      for (const c of layout.numeric_cols) {
        const label = tidy(rowLabel(row, layout)) || `Row ${Number(r) + 1}`;
        const column = tidy(heads.map((h) => h[c] || "").join(" ")) || `column ${c + 1}`;
        cells.set(`${r}:${c}`, blank(`${r}:${c}`, `${label} · ${column}`, (row[c] || "").trim()));
      }
    }
  }

  for (const check of checks || []) {
    const key = keyOf(check.row, check.col);
    if (!check.ok || !key) continue;
    const total = cells.get(key)!;
    total.covered = true;
    // This check is reported at the column's last number, which is not its total.
    if (check.rule === "percentages add up to 100") {
      total.usedBy.push({ key, rule: check.rule });
      continue;
    }
    const uses = (check.inputs || []).map((row) => keyOf(row, check.col)).filter((k): k is string => k !== null);
    total.proofs.push({ rule: check.rule, uses: uses.length ? uses : null });
    for (const k of uses) {
      const used = cells.get(k)!;
      used.covered = true;
      used.usedBy.push({ key, rule: check.rule });
    }
  }

  let coverage: TableState["coverage"] = null;
  if (layout && checks) {
    const numbers = [...cells.values()].filter((c) => isNumber(c.value) || c.covered);
    coverage = { covered: numbers.filter((c) => c.covered).length, total: numbers.length };
  }
  return finish(item, cells, coverage, Boolean(checks?.length),
    issues.map((i) => ({ key: keyOf(i.row, i.col), text: i.suspect ? `${i.message} ${i.suspect}.` : i.message })),
    item.review.low_confidence.flatMap((l) => {
      const key = keyOf(l.row, l.col);
      return key ? [{ key, confidence: l.confidence }] : [];
    }),
    item.analytics.anomalies.map((a) => ({ key: keyOf(a.row, a.col), text: a.message })));
}

/** An invoice's checks are fixed, so what passed follows from the failures reported. */
function invoiceState(item: Item): TableState {
  const t = item.table as InvoiceTable;
  const cells = new Map<string, CellState>();
  const lines = t.line_items || [];
  // The reader stores 0 with no confidence when it could not read a number: that is not a value.
  const unread = (v: number | undefined | null, confidence?: number) => v == null || (v === 0 && confidence === 0);
  const add = (key: string, where: string, v: number | undefined | null, confidence?: number) =>
    cells.set(key, blank(key, where, unread(v, confidence) ? "" : String(v)));

  lines.forEach((l, i) => {
    for (const f of LINE_FIELDS) {
      add(`line:${i}:${f}`, `${tidy(l.description || "") || `Line ${i + 1}`} · ${FIELD_NAMES[f]}`, l[f], l.confidence?.[f]);
    }
  });
  for (const f of TOTAL_FIELDS) add(`total:${f}`, FIELD_NAMES[f], t[f], t.totals_confidence?.[f]);

  const failedAt = new Set(item.validation.issues.map((i) => i.location));
  const pass = (total: string, uses: string[], rule: string) => {
    if ([total, ...uses].some((k) => !cells.get(k)?.value)) return;      // a missing number proves nothing
    const cell = cells.get(total)!;
    cell.covered = true;
    cell.proofs.push({ rule, uses });
    for (const k of uses) {
      cells.get(k)!.covered = true;
      cells.get(k)!.usedBy.push({ key: total, rule });
    }
  };
  lines.forEach((_, i) => {
    if (!failedAt.has(`line_items[${i}]`)) {
      pass(`line:${i}:line_total`, [`line:${i}:qty`, `line:${i}:unit_price`], "quantity × unit price");
    }
  });
  if (lines.length && !failedAt.has("subtotal")) {
    pass("total:subtotal", lines.map((_, i) => `line:${i}:line_total`), "sum of the line totals");
  }
  if (!failedAt.has("grand_total")) {
    // With no tax printed, the check is simply: subtotal = grand total.
    pass("total:grand_total", t.tax == null ? ["total:subtotal"] : ["total:subtotal", "total:tax"],
      t.tax == null ? "equals the subtotal" : "subtotal + tax");
  }

  const keyOf = (location: string) => {
    const line = /^line_items\[(\d+)\]$/.exec(location);
    const key = line ? `line:${line[1]}:line_total` : `total:${location}`;
    return cells.has(key) ? key : null;
  };
  const place = (row?: number, field?: string) => {
    const key = row != null ? `line:${row}:${field}` : `total:${field}`;
    return cells.has(key) ? key : null;
  };
  const numbers = [...cells.values()].filter((c) => c.value);
  return finish(item, cells, { covered: numbers.filter((c) => c.covered).length, total: numbers.length }, lines.length > 0,
    item.validation.issues.map((i) => ({ key: keyOf(i.location), text: i.message })),
    item.review.low_confidence.flatMap((l) => {
      const key = place(l.row, l.field);
      return key ? [{ key, confidence: l.confidence }] : [];
    }),
    item.analytics.anomalies.map((a) => ({ key: place(a.row, a.field), text: a.message })));
}

export function tableState(item: Item): TableState {
  const s = item.table.kind === "generic" ? genericState(item) : invoiceState(item);
  for (const x of item.suggestions || []) {
    const problem = s.problems.find((p) => p.id === `failed-${x.issue}`);
    const cell = s.cells.get(x.key);
    if (!problem || !cell) continue;
    if (problem.key) s.cells.get(problem.key)!.causes.push(x);
    if (x.likely) {
      cell.fix = x.to;
      problem.text += ` It would pass if ${cell.where} were ${x.to}, not ${x.from}.`;
      problem.key = x.key;                 // open the number to correct, not the total that failed
    }
  }
  if (item.table.small_text) {
    s.problems.splice(s.failed, 0, { id: "small-text", kind: "low", key: null,
      text: "The text in this picture is very small, so many numbers may be wrong. Try a larger picture." });
  }
  return s;
}

/** An outline on the picture of the page. */
export interface Mark { key: string; box: number[]; tone: "fail" | "fix" | "used" | null; selected: boolean }

/** Failed totals and numbers to compare are always outlined; the selected number and what it adds up, on top. */
export function pageMarks(item: Item, s: TableState, selected: string | null): Mark[] {
  const uses = new Set(selected ? s.cells.get(selected)?.proofs.flatMap((p) => p.uses || []) : []);
  return Object.entries(item.table.boxes || {}).flatMap(([key, box]) => {
    const cell = s.cells.get(key);
    if (!cell || box.length !== 4) return [];
    const tone = cell.failed.length ? "fail" : cell.fix ? "fix" : uses.has(key) ? "used" : null;
    return tone || key === selected ? [{ key, box, tone, selected: key === selected } as Mark] : [];
  });
}

/** Should this number look different from the ones in passing checks? Never when the count is unknown. */
export function isShaded(s: TableState, key: string | null): boolean {
  const cell = key ? s.cells.get(key) : undefined;
  return s.coverage !== null && cell !== undefined && !cell.covered && isNumber(cell.value);
}

/** A row's name. In a list the first column is often a date, which needs the description beside it. */
export function rowLabel(row: string[], layout: { label_col: number; numeric_cols: number[] }): string {
  const own = row[layout.label_col] || "";
  if (!/^\s*(\d{1,2}[\s/.-]*([a-z]{3,9}|\d{1,2})[\s,/.-]*(\d{2,4})?|\d{4}-\d\d-\d\d)\s*$/i.test(own)) return own;
  const rest = row.filter((x, i) => i !== layout.label_col && !layout.numeric_cols.includes(i) && /[a-z]/i.test(x));
  return [own.trim(), ...rest.map((x) => x.trim())].join(" · ");
}

/* ---------- words ---------- */

export function coverageText(s: Pick<TableState, "coverage" | "checksRun">): string {
  if (!s.coverage) return "Passing-check count unavailable.";
  const { covered, total } = s.coverage;
  if (!total) return "No numbers were read.";
  const count = `${covered} of ${total} numbers checked.`;
  return s.checksRun ? count : `No checks could be run. ${count}`;
}

type Facts = Pick<TableSummary, "failed" | "checks_run" | "low_confidence" | "unusual" | "corrections" | "reviewed">;

/** A table's findings in order of importance. Never empty, and never "verified". */
export function findings(f: Omit<Facts, "reviewed">): { tone: Tone; text: string }[] {
  const out: { tone: Tone; text: string }[] = [];
  if (f.failed) out.push({ tone: "fail", text: f.failed === 1 ? "1 check fails" : `${f.failed} checks fail` });
  if (f.low_confidence) out.push({ tone: "warn", text: `${plural(f.low_confidence, "number")} hard to read` });
  if (f.unusual) out.push({ tone: "warn", text: plural(f.unusual, "unusual value") });
  if (!f.checks_run) out.push({ tone: "plain", text: "No checks could be run" });
  if (f.corrections) out.push({ tone: "plain", text: `${plural(f.corrections, "number")} corrected` });
  if (!out.length) out.push({ tone: "plain", text: "No problems detected" });
  return out;
}

/** Sign-off is a decision, so it always says what it was made in spite of. */
export function signOffText(f: Pick<Facts, "reviewed" | "failed">): string {
  if (!f.reviewed) return "Not signed off";
  return f.failed ? `Signed off with ${plural(f.failed, "failed check")}` : "Signed off";
}

export const factsOf = (item: Item, s: TableState): Facts => ({
  failed: s.failed, checks_run: s.checksRun, reviewed: item.reviewed, corrections: item.corrections.length,
  low_confidence: item.review.low_confidence.length, unusual: item.analytics.anomalies.length,
});

/** What a correction changed, in numbers. It says nothing about whether the new value is true. */
export function changeText(before: TableState, after: TableState): string {
  const fails = (n: number) => (n === 0 ? "no checks fail" : n === 1 ? "1 check fails" : `${n} checks fail`);
  const parts = [before.failed === after.failed ? `Still, ${fails(after.failed)}.` : `Before, ${fails(before.failed)}. Now, ${fails(after.failed)}.`];
  if (before.coverage && after.coverage && before.coverage.covered !== after.coverage.covered) {
    parts.push(`Numbers checked: ${before.coverage.covered} before, ${after.coverage.covered} now.`);
  }
  // Checks are worked out from the numbers, so an edit can make a failing check disappear
  // without passing. Never let that read as a fix.
  const gone = [...before.cells.values()].filter((c) => {
    const now = after.cells.get(c.key);
    return c.failed.length > 0 && !now?.failed.length && !now?.proofs.length && !now?.usedBy.some((u) => u.key === c.key);
  }).length;
  if (gone) {
    parts.push(`${gone === 1 ? "A check that failed can" : `${gone} checks that failed can`} no longer be run. That doesn’t mean the problem is fixed.`);
  }
  return parts.join(" ");
}

/** Everything worth saying about one number, for its button's accessible name. */
export function cellLabel(c: CellState): string {
  return [
    `${c.where}: ${c.value || "not read"}`,
    c.failed.length ? "a check fails here" : "",
    c.low !== null ? "hard to read" : "",
    c.unusual.length ? "unusual value" : "",
    c.original !== null ? `corrected from ${c.original || "nothing"}` : "",
    c.value ? (c.covered ? "checked" : "not checked") : "",
  ].filter(Boolean).join(", ");
}

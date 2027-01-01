export interface Confidence {
  description?: number;
  qty?: number;
  unit_price?: number;
  line_total?: number;
}

export interface LineItem {
  description: string;
  qty: number | null;           // null: not printed (a flat fee), or not read (then its confidence is 0)
  unit_price: number | null;
  line_total: number | null;
  confidence?: Confidence;
}

/** An invoice: fixed QTY / UNIT PRICE / AMOUNT layout, checked by the invoice reasoner. */
export interface InvoiceTable {
  kind?: "invoice";
  vendor?: string;
  invoice_no?: string;
  line_items: LineItem[];
  subtotal?: number;
  tax?: number;
  grand_total?: number;
  /** Other charges between the subtotal and the grand total, as printed: a second tax, a discount, delivery. */
  extras?: { label: string; amount: number; confidence?: { amount?: number } }[];
  totals_confidence?: Record<string, number>;
  small_text?: boolean;
}

/** Any other financial table (balance sheet, P&L, ...), checked by the generic reasoner. */
export interface GenericTable {
  kind: "generic";
  cells: string[][];
  confidence: number[][];
  small_text?: boolean;         // letters too small to read reliably
}

export type Table = InvoiceTable | GenericTable;

export interface Issue {
  location: string;
  kind: "line" | "subtotal" | "total" | "identity" | "row_total" | "percent";
  expected: number;
  actual: number;
  message: string;
  row?: number;
  col?: number;
  suspect?: string;
}

export interface Check {
  row: number;
  col: number;
  rule: string;
  ok: boolean;
  /** Rows added to reach the total, in the same column. Recorded only for passing total checks. */
  inputs?: number[];
}

/** A check on an invoice. `key` is the total and `uses` the numbers behind it. */
export interface InvoiceCheck {
  location: string;
  key: string;
  uses: string[];
  rule: string;
  ok: boolean;
}

export interface Validation {
  status: "ok" | "error";
  issues: Issue[];
  checks?: Check[] | InvoiceCheck[];
  layout?: {
    header_rows: number;
    label_col: number;
    numeric_cols: number[];
    row_kinds: Record<string, "section" | "detail" | "total" | "ratio">;
  };
}

/** Human-in-the-loop: does a person need to look at this table, and why. */
export interface Review {
  state: "verified" | "needs_review" | "unverified";
  reasons: string[];
  low_confidence: { where: string; value: string | number; confidence: number; row?: number; col?: number; field?: string }[];
}

/** A number worth a look. Not an error: unusual values can be real. */
export interface Anomaly {
  kind: "jump" | "outlier" | "sign" | "invoice";
  message: string;
  row: number;
  col?: number;
  other_col?: number;   // the neighbouring year it was compared with
  field?: string;       // invoices
}

/** A fact computed by a fixed formula from printed values. */
export interface Insight {
  text: string;
  formula: string;
  inputs: { row: number; col: number }[];
  provisional: boolean; // the table is unverified, or an input is flagged
}

export interface Analytics {
  anomalies: Anomaly[];
  insights: Insight[];
}

/** Another reading of one number that would make a failed check pass. Never applied by itself. */
export interface Suggestion {
  issue: number;        // position of the failed check in validation.issues
  key: string;          // which number
  from: string;
  to: string;
  likely: boolean;      // stands out from the other explanations; still has to be compared with the source
}

/** One correction a reviewer made. */
export interface Correction {
  key: string;      // which cell: "r:c" (generic) or "line:i:field" / "total:field" / "extra:i:amount" (invoice)
  where: string;    // human-readable location
  from: string;     // value as extracted
  to: string;       // value after correction
}

/** One saved table. `version` goes up on every change; the server refuses changes to an old one. */
export interface Item {
  id: string;
  version: number;
  page: number;
  table: Table & {
    source?: "pdf-text" | "ocr";
    /** The table's place on its page: pixels of the full-size page, and fractions of the page. */
    bbox?: number[];
    bbox_norm?: number[];
    /** Where each number stands on the page, as fractions, by correction key. Missing on older tables. */
    boxes?: Record<string, number[]>;
  };
  validation: Validation;
  review: Review;
  analytics: Analytics;
  suggestions?: Suggestion[];   // missing on tables saved before suggestions existed
  corrections: Correction[];
  reviewed: boolean;
  reviewed_at: string | null;
}

/** A saved document. */
export interface Doc {
  id: string;
  name: string;
  created_at: string;
  pages_total: number;
  pages_read: number;
  /** Rendered pages (data URLs) keyed by page number. */
  page_images: Record<string, string>;
  items: Item[];
}

/** A table still waiting for a person. `index` is its position in the document. */
export interface Waiting {
  index: number;
  page: number;
  state: Review["state"];
  reasons: string[];
  unusual: number;
  corrections: number;
}

/** One table in a list. lib/status.ts puts it into words. */
export interface TableSummary {
  index: number;
  page: number;
  reviewed: boolean;
  checks_run: boolean;
  failed: number;
  low_confidence: number;
  unusual: number;
  corrections: number;
  waiting: boolean;
}

export interface DocSummary {
  id: string;
  name: string;
  created_at: string;
  pages_total: number;
  tables: number;
  waiting: Waiting[];
  summaries: TableSummary[];
}

/** One saved number, copied from its table, with its source and how far to trust it. */
export interface Fact {
  label: string;
  section: string;
  column: string;
  value: string;
  status: "reviewed" | "checked" | "needs_review" | "unchecked";
  key: string;
  document_id: string;
  document: string;
  table_id: string;
  table_index: number;
  page: number;
  year: number | null;
  unit: string;                 // as printed in the headings ("millions"), or ""
  list?: boolean;               // from a list, such as a bank statement: show its whole row
}

/** A sum worked out by the backend from saved numbers, with its working. */
export interface Calculation {
  op: "change" | "ratio" | "average" | "extreme" | "documents";
  value: string;
  text: string;
  formula: string;
  note: string;
  provisional: boolean;         // one of its numbers needs review
}

/** "possible": shown, but the second check did not confirm it is what was asked. */
/** Several facts for a question that names no single row, such as "how is the company doing?". */
export interface Brief {
  title: string;
  lines: (Omit<Calculation, "op"> & { facts: Fact[] })[];
  note: string;
}

export interface AskResult {
  question: string;             // as understood: a follow-up is filled in from the question before it
  state: "answered" | "possible" | "not_found" | "model_unavailable";
  message: string;
  answers: Fact[];              // with a calculation, the numbers that went into it
  calculation: Calculation | null;
  brief: Brief | null;
  related: Fact[];
  choices: { label: string; question: string; document_id: string | null }[];   // what an unclear question could mean
}

export interface FigurePoint {
  year: number;
  value: string;                // as printed
  number: number;
  status: Fact["status"];
  unit: string;
  document_id: string;
  table_index: number;
  page: number;
}
export interface Figure { id: string; name: string; points: FigurePoint[]; change: Calculation | null }

/** One document at a glance (backend: overview.py). */
export interface Overview {
  figures: Figure[];
  conflicts: { name: string; year: number; facts: FigurePoint[] }[];
  insights: { text: string; formula: string; provisional: boolean; table_index: number; page: number }[];
  warnings: { kind: "check" | "unusual"; message: string; table_index: number; page: number }[];
  /** Lines largest first. `share` is null when a line is a credit or was not read. */
  invoices: { table_index: number; page: number; grand_total: number | null; provisional: boolean;
    lines: { name: string; amount: number; share: number | null }[] }[];
  comparison: { name: string; facts: FigurePoint[]; change: Calculation | null }[] | null;
}

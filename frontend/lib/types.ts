export interface Confidence {
  description?: number;
  qty?: number;
  unit_price?: number;
  line_total?: number;
}

export interface LineItem {
  description: string;
  qty: number;
  unit_price: number;
  line_total: number;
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
  _provider?: string;
}

/** Any other financial table (balance sheet, P&L, ...), checked by the generic reasoner. */
export interface GenericTable {
  kind: "generic";
  cells: string[][];
  confidence: number[][];
  _provider?: string;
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
}

export interface Validation {
  status: "ok" | "error";
  issues: Issue[];
  checks?: Check[];
  layout?: {
    header_rows: number;
    label_col: number;
    numeric_cols: number[];
    row_kinds: Record<string, "section" | "detail" | "total">;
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

/** One correction a reviewer made. */
export interface Correction {
  key: string;      // which cell: "r:c" (generic) or "line:i:field" / "total:field" (invoice)
  where: string;    // human-readable location
  from: string;     // value as extracted
  to: string;       // value after correction
}

/** One table found in the document. */
export interface Item {
  page: number;
  table: Table & { source?: "pdf-text" | "ocr" };
  validation: Validation;
  review?: Review;
  analytics?: Analytics;
  /** Client-side review state. */
  corrections?: Correction[];
  reviewed?: boolean;
}

export interface ExtractResult {
  items: Item[];
  pages_total: number;
  pages_read: number;
  /** Rendered PDF pages (data URLs) keyed by page number; empty for image uploads. */
  page_images: Record<string, string>;
  table: Table;
  validation: Validation;
}

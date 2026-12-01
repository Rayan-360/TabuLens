"use client";

import { useState } from "react";
import { revalidate, submitDocument } from "@/lib/api";
import type { Correction, ExtractResult, Item, Table, Validation } from "@/lib/types";
import {
  UploadDropzone, SamplePicker, ResultsTable, ValidationSummary, StatusLine, ConfidenceLegend, IconMark,
  TablePicker, ReviewPanel, AnalyticsPanel,
} from "./components";

type Result = ExtractResult & { _ms: number };

/** Older backends return a single table; treat it as a one-item document. */
function itemsOf(r: Result): Item[] {
  return r.items?.length ? r.items : [{ page: 1, table: r.table, validation: r.validation }];
}

/** Status across every table in the document, for the header line. */
function overall(items: Item[]): Validation {
  const issues = items.flatMap((it) => it.validation.issues || []);
  return { status: issues.length ? "error" : "ok", issues };
}

function parseAmount(text: string): number {
  const t = text.replace(/[$,\s]/g, "");
  const neg = /^\(.*\)$/.test(t);
  const n = Number(t.replace(/[()]/g, ""));
  if (!t || Number.isNaN(n)) throw new Error(`"${text}" is not a number.`);
  return neg ? -n : n;
}

/** A copy of the table with one corrected cell; a corrected cell counts as fully confident. */
function applyCorrection(table: Table, key: string, to: string): Table {
  const t = structuredClone(table) as Table;
  if (t.kind === "generic") {
    const [r, c] = key.split(":").map(Number);
    t.cells[r][c] = to;
    if (t.confidence?.[r]) t.confidence[r][c] = 1;
    return t;
  }
  const value = parseAmount(to);
  const [kind, a, b] = key.split(":");
  if (kind === "line") {
    const line = t.line_items[Number(a)];
    (line as unknown as Record<string, number>)[b] = value;
    line.confidence = { ...(line.confidence || {}), [b]: 1 };
  } else {
    (t as unknown as Record<string, number>)[a] = value;
    const tc = (t as unknown as { totals_confidence?: Record<string, number> });
    tc.totals_confidence = { ...(tc.totals_confidence || {}), [a]: 1 };
  }
  return t;
}

function csvOf(table: Table): string {
  const esc = (v: unknown) => {
    const s = v == null ? "" : String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  if (table.kind === "generic") return table.cells.map((r) => r.map(esc).join(",")).join("\n");
  const rows: unknown[][] = [["Description", "Qty", "Unit price", "Line total"],
    ...table.line_items.map((l) => [l.description, l.qty, l.unit_price, l.line_total]),
    ["Subtotal", "", "", table.subtotal], ["Tax", "", "", table.tax], ["Grand total", "", "", table.grand_total]];
  return rows.map((r) => r.map(esc).join(",")).join("\n");
}

function download(name: string, text: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  a.click();
  URL.revokeObjectURL(url);
}

export default function Home() {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Result | null>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [fileName, setFileName] = useState("document");
  const [preview, setPreview] = useState<string | null>(null);
  const [isPdf, setIsPdf] = useState(false);
  const [selected, setSelected] = useState(0);
  const [checking, setChecking] = useState(false);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function handleFile(file: File) {
    setBusy(true); setError(null); setResult(null); setItems([]); setSelected(0); setReviewError(null);
    const pdf = file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf");
    setIsPdf(pdf);
    setFileName(file.name.replace(/\.[^.]+$/, "") || "document");
    setPreview((p) => { if (p) URL.revokeObjectURL(p); return pdf ? null : URL.createObjectURL(file); });
    try {
      const r = await submitDocument(file);
      const its = itemsOf(r);
      // Start on the first table that needs a person, if any.
      const first = its.findIndex((it) => it.review?.state === "needs_review" || it.validation.status === "error");
      setSelected(first < 0 ? 0 : first);
      setItems(its);
      setResult(r);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally { setBusy(false); }
  }

  function reset() {
    setResult(null); setItems([]); setError(null); setSelected(0); setReviewError(null);
    setPreview((p) => { if (p) URL.revokeObjectURL(p); return null; });
  }

  function updateItem(i: number, patch: Partial<Item>) {
    setItems((all) => all.map((it, k) => (k === i ? { ...it, ...patch } : it)));
  }

  /** A reviewer corrected one cell: record it, then re-check the whole table. */
  async function onEdit(key: string, where: string, from: string, to: string) {
    const i = selected;
    const it = items[i];
    setReviewError(null);
    let table: Table;
    try {
      table = applyCorrection(it.table, key, to);
    } catch (e) {
      setReviewError(e instanceof Error ? e.message : String(e));
      return;
    }
    const prev = it.corrections || [];
    const existing = prev.find((c) => c.key === key);
    const original = existing ? existing.from : from;
    const corrections: Correction[] = original === to
      ? prev.filter((c) => c.key !== key)                                    // changed back: no correction
      : existing ? prev.map((c) => (c.key === key ? { ...c, to } : c)) : [...prev, { key, where, from, to }];
    updateItem(i, { table: table as Item["table"], corrections, reviewed: false,
      analytics: undefined });                     // never show insights computed from the old value
    setChecking(true);
    try {
      const { validation, review, analytics } = await revalidate(table);
      updateItem(i, { validation, review, analytics });
    } catch (e) {
      setReviewError(e instanceof Error ? e.message : String(e));
    } finally { setChecking(false); }
  }

  function onDownload(fmt: "json" | "csv") {
    const it = items[selected];
    const base = `${fileName}-page${it.page}-table${selected + 1}${it.corrections?.length ? "-corrected" : ""}`;
    if (fmt === "csv") return download(`${base}.csv`, csvOf(it.table), "text/csv");
    download(`${base}.json`, JSON.stringify({
      document: fileName, page: it.page,
      review: { state: it.reviewed ? "reviewed" : it.review?.state, reasons: it.review?.reasons, corrections: it.corrections || [] },
      checks: { status: it.validation.status, issues: it.validation.issues.map((x) => x.message) },
      analytics: it.analytics,
      table: it.table,
    }, null, 2), "application/json");
  }

  const item = items[selected];
  const pageImage = item && result?.page_images?.[String(item.page)];
  const sourceImage = pageImage || (!isPdf ? preview : null);
  const pagesNote = result && result.pages_total > result.pages_read
    ? ` · first ${result.pages_read} of ${result.pages_total} pages read` : "";
  const edited = new Set((item?.corrections || []).map((c) => c.key));

  return (
    <>
      <header className="topbar">
        <div className="wrap topbar-in">
          <span className="word"><span className="mk"><IconMark /></span>TabuLens</span>
          <span className="tag">Financial table verification</span>
        </div>
      </header>

      <main className="wrap">
        {!result || !item ? (
          <>
            {!busy && (
              <section className="intro">
                <h1>Trust the numbers,<br />not <em>just</em> the text.</h1>
                <p>
                  TabuLens reads the financial tables in a document and checks that their
                  arithmetic holds — surfacing the errors extraction alone leaves behind.
                </p>
              </section>
            )}
            <div style={{ maxWidth: 560, margin: "0 auto", paddingTop: busy ? 80 : 0, paddingBottom: 40 }}>
              <UploadDropzone onFile={handleFile} busy={busy} />
              {!busy && <SamplePicker onPick={handleFile} busy={busy} />}
              {error && (
                <div className="note bad" role="alert" style={{ marginTop: 16 }}>
                  <div><div className="nt">Couldn’t read that document</div>
                    <div style={{ color: "var(--ink-2)", fontSize: 14 }}>{error}</div></div>
                </div>
              )}
            </div>
          </>
        ) : (
          <div className="rise" style={{ paddingTop: 36 }}>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between",
              gap: 16, flexWrap: "wrap", paddingBottom: 26, borderBottom: "1px solid var(--hair)" }}>
              <div style={{ display: "flex", alignItems: "baseline", gap: 14, flexWrap: "wrap" }}>
                <StatusLine validation={overall(items)}
                  unchecked={items.every((it) => it.validation.status === "ok" && it.review?.state === "unverified")} />
                <span className="meta">
                  {items.length} table{items.length === 1 ? "" : "s"} · read in {(result._ms / 1000).toFixed(1)}s{pagesNote}
                </span>
              </div>
              <button className="btn quiet" onClick={reset}>Check another</button>
            </div>

            <TablePicker items={items} selected={selected} onSelect={(i) => { setSelected(i); setReviewError(null); }} />

            <div className="results" style={{ paddingTop: 32 }}>
              <aside className="source-sticky">
                <div className="label">Source document{isPdf ? ` · page ${item.page}` : ""}</div>
                {sourceImage && (
                  <div className="source-frame">
                    <img src={sourceImage} alt={`Page ${item.page} of the uploaded document`} />
                  </div>
                )}
              </aside>

              <section>
                <ValidationSummary validation={item.validation} generic={item.table.kind === "generic"} />
                <AnalyticsPanel analytics={item.analytics} reviewed={item.reviewed} />
                <ReviewPanel review={item.review} unusual={item.analytics?.anomalies.length ?? 0} reviewed={item.reviewed} corrections={item.corrections || []}
                  checking={checking} error={reviewError}
                  onMarkReviewed={(v) => updateItem(selected, { reviewed: v })} onDownload={onDownload} />
                <ResultsTable table={item.table} validation={item.validation}
                  anomalies={item.analytics?.anomalies} onEdit={item.reviewed ? undefined : onEdit} edited={edited} />
                <ConfidenceLegend />
                <p className="foot">
                  {item.table.source === "pdf-text"
                    ? "Read from the PDF’s own text, so every character is exact. "
                    : "Read from the image by OCR; the dots show how sure the reader was. "}
                  A red figure is flagged by the checker — the arithmetic itself is wrong,
                  regardless of how confident the reader was in that field.
                </p>
              </section>
            </div>
          </div>
        )}
      </main>

      <footer className="pagefoot">
        <div className="wrap pagefoot-in">
          <span>TabuLens — verification layer for extracted financial tables</span>
          <span>Extraction is the input. Trust is the product.</span>
        </div>
      </footer>
    </>
  );
}

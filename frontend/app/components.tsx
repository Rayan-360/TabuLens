"use client";

import { useRef, useState } from "react";
import type { Analytics, Anomaly, Correction, GenericTable, Item, Review, Table, Validation } from "@/lib/types";

type S = React.SVGProps<SVGSVGElement>;

/* ---------- icons ---------- */

export function IconMark(p: S) {
  return (
    <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor"
      strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...p}>
      <rect x="3.5" y="3.5" width="17" height="17" rx="2.5" />
      <path d="M3.5 9h17M9 9v11.5" />
      <circle cx="15.2" cy="14.2" r="2" /><path d="m16.8 15.8 1.9 1.9" />
    </svg>
  );
}
function IconCheck(p: S) {
  return (
    <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...p}>
      <path d="M20 6 9 17l-5-5" />
    </svg>
  );
}
function IconAlert(p: S) {
  return (
    <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor"
      strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...p}>
      <path d="M12 8.5v4.5M12 16.5h.01M10.6 4.3 2.5 18a1.8 1.8 0 0 0 1.5 2.7h16a1.8 1.8 0 0 0 1.5-2.7L13.4 4.3a1.6 1.6 0 0 0-2.8 0Z" />
    </svg>
  );
}
function IconUpload(p: S) {
  return (
    <svg viewBox="0 0 24 24" width="21" height="21" fill="none" stroke="currentColor"
      strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...p}>
      <path d="M12 15V4m0 0L8 8m4-4 4 4M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3" />
    </svg>
  );
}
export function Spinner() {
  return (
    <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true" style={{ animation: "sp .7s linear infinite" }}>
      <style>{`@keyframes sp{to{transform:rotate(360deg)}}`}</style>
      <circle cx="12" cy="12" r="8.5" fill="none" stroke="currentColor" strokeOpacity="0.18" strokeWidth="2.4" />
      <path d="M20.5 12a8.5 8.5 0 0 0-8.5-8.5" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" />
    </svg>
  );
}

/* ---------- confidence ---------- */

function confColor(score?: number): string {
  if (score == null) return "var(--hair-strong)";
  if (score >= 0.85) return "var(--ok)";
  if (score >= 0.6) return "var(--warn)";
  return "var(--bad)";
}
function Dot({ score }: { score?: number }) {
  const pct = score == null ? "n/a" : `${Math.round(score * 100)}%`;
  return <span className="dot" style={{ background: confColor(score) }} title={`confidence ${pct}`} aria-label={`confidence ${pct}`} />;
}
function Num({ value, score, flag, cls = "", edited }: {
  value?: number | string; score?: number; flag?: boolean; cls?: string; edited?: boolean;
}) {
  return (
    <span className={`num${flag ? " flag" : ""}${edited ? " edited" : ""}${cls ? " " + cls : ""}`}
      title={edited ? "Corrected by the reviewer" : undefined}>
      {typeof value === "number" ? value.toFixed(2) : value}
      {score !== undefined && <Dot score={edited ? 1 : score} />}
    </span>
  );
}

/** Wraps a value so a reviewer can click it and type a correction. */
function Editable({ value, label, onCommit, children }: {
  value: string; label: string; onCommit?: (v: string) => void; children: React.ReactNode;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  const done = useRef(false);
  if (!onCommit) return <>{children}</>;
  if (editing) {
    const finish = (save: boolean) => {
      if (done.current) return;
      done.current = true;
      setEditing(false);
      if (save && draft.trim() && draft.trim() !== value.trim()) onCommit(draft.trim());
    };
    return (
      <input className="cell-input" autoFocus value={draft} aria-label={`Correct ${label}`}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter") finish(true); if (e.key === "Escape") finish(false); }}
        onBlur={() => finish(true)} />
    );
  }
  return (
    <button type="button" className="cell-edit" title={`Click to correct ${label}`}
      onClick={() => { done.current = false; setDraft(value); setEditing(true); }}>
      {children}
    </button>
  );
}

/* ---------- status line ---------- */

export function StatusLine({ validation, unchecked }: { validation: Validation; unchecked?: boolean }) {
  if (unchecked) return <span className="status">Nothing to check</span>;
  const ok = validation.status === "ok";
  return (
    <span className={`status ${ok ? "ok" : "bad"}`}>
      {ok ? <IconCheck /> : <IconAlert />}
      {ok ? "Checks passed" : `${validation.issues.length} issue${validation.issues.length > 1 ? "s" : ""} found`}
    </span>
  );
}

/* ---------- validation note ---------- */

function checksSentence(validation: Validation): string {
  const checks = validation.checks || [];
  const passed = checks.filter((c) => c.ok).length;
  const identity = checks.some((c) => c.rule.startsWith("Assets"));
  return `${passed} of ${checks.length} checks passed: every total matches the rows it adds up` +
    (identity ? ", and Assets = Liabilities + Equity." : ".");
}

export function ValidationSummary({ validation, generic }: { validation: Validation; generic?: boolean }) {
  const ok = validation.status === "ok";
  if (ok && generic && !validation.checks?.length) {
    return (                                       // passing zero checks is not a pass
      <div className="note" role="status" style={{ background: "var(--surface)" }}>
        <div>
          <div className="nt">No arithmetic to check</div>
          <div style={{ color: "var(--ink-2)", fontSize: 14 }}>
            No totals here could be checked, so these numbers have not been verified.
          </div>
        </div>
      </div>
    );
  }
  return (
    <div className={`note ${ok ? "ok" : "bad"}`} role="status">
      <span className="ni">{ok ? <IconCheck /> : <IconAlert />}</span>
      <div>
        <div className="nt">{ok ? "All arithmetic reconciles" : "Arithmetic error detected"}</div>
        {ok ? (
          <div style={{ color: "var(--ink-2)", fontSize: 14 }}>
            {generic ? checksSentence(validation) : "Line totals, subtotal and grand total are mutually consistent."}
          </div>
        ) : (
          <>
            <ul style={{ margin: "5px 0 0", paddingLeft: 17, color: "var(--ink)" }}>
              {validation.issues.map((i, k) => (
                <li key={k} style={{ marginBottom: 4 }}>
                  {i.message}
                  {i.suspect && <div style={{ color: "var(--ink-2)", fontSize: 13.5 }}>Likely cause: {i.suspect}.</div>}
                </li>
              ))}
            </ul>
            {generic && (
              <div style={{ color: "var(--ink-2)", fontSize: 13.5, marginTop: 6 }}>{checksSentence(validation)}</div>
            )}
          </>
        )}
      </div>
    </div>
  );
}

/* ---------- data panel: any financial table ---------- */

type EditFn = (key: string, where: string, from: string, to: string) => void;

function GenericResults({ table, validation, anomalies = [], onEdit, edited }: {
  table: GenericTable; validation: Validation; anomalies?: Anomaly[]; onEdit?: EditFn; edited: Set<string>;
}) {
  const layout = validation.layout;
  const headerRows = layout?.header_rows ?? 1;
  const labelCol = layout?.label_col ?? 0;
  const numeric = new Set(layout?.numeric_cols ?? []);
  const kinds = layout?.row_kinds ?? {};
  const bad = new Map((validation.issues || []).filter((i) => i.row != null)
    .map((i) => [`${i.row}:${i.col}`, i]));
  const odd = new Map(anomalies.filter((a) => a.col != null).map((a) => [`${a.row}:${a.col}`, a]));
  const okChecks = new Map((validation.checks || []).filter((c) => c.ok)
    .map((c) => [`${c.row}:${c.col}`, c.rule]));
  const nCols = Math.max(0, ...table.cells.map((r) => r.length));
  const cols = Array.from({ length: nCols }, (_, c) => c)
    .filter((c) => c === labelCol || numeric.has(c));
  const head = table.cells.slice(0, headerRows);
  const body = table.cells.map((row, r) => ({ row, r })).slice(headerRows);
  const conf = (r: number, c: number) => table.confidence?.[r]?.[c];

  return (
    <div className="data">
      <div className="data-h">
        <span className="v">Financial table</span>
        <span className="n">{body.length} rows · {cols.length - 1} value column{cols.length - 1 === 1 ? "" : "s"}</span>
      </div>
      <div className="data-b">
        <table className="inv gen">
          <thead>
            {head.map((row, h) => (
              <tr key={h}>
                {cols.map((c) => <th key={c} className={c === labelCol ? "" : "r"}>{row[c] || ""}</th>)}
              </tr>
            ))}
          </thead>
          <tbody>
            {body.map(({ row, r }) => {
              const kind = kinds[String(r)] ?? "detail";
              const rowBad = cols.some((c) => bad.has(`${r}:${c}`));
              return (
                <tr key={r} className={`${kind === "section" ? "sec" : kind === "total" ? "tot" : ""}${rowBad ? " bad" : ""}`}>
                  {cols.map((c) => {
                    if (c === labelCol) return <td key={c} className="desc">{row[c]}</td>;
                    const key = `${r}:${c}`;
                    const issue = bad.get(key);
                    const rule = okChecks.get(key);
                    const unusual = odd.get(key);
                    const text = row[c] || "";
                    const isEdited = edited.has(key);
                    const where = `${(row[labelCol] || `Row ${r + 1}`).trim()} · ${(head.map((h) => h[c]).join(" ").trim()) || `column ${c + 1}`}`;
                    return (
                      <td key={c} className="r" title={issue ? issue.message : unusual ? unusual.message : rule ? `Checked: ${rule}` : undefined}>
                        {(text || (onEdit && kind !== "section")) && (
                          <Editable value={text} label={where}
                            onCommit={onEdit && ((v) => onEdit(key, where, text, v))}>
                            <span className={`num${issue ? " flag" : unusual ? " odd" : ""}${isEdited ? " edited" : ""}`}>
                              {rule && !issue && <span className="tick" aria-label="checked">✓</span>}
                              {text || <span className="empty">—</span>}
                              {text && <Dot score={isEdited ? 1 : conf(r, c)} />}
                            </span>
                          </Editable>
                        )}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/* ---------- data panel: header + table ---------- */

export function ResultsTable({ table, validation, anomalies, onEdit, edited = new Set() }: {
  table: Table; validation: Validation; anomalies?: Anomaly[]; onEdit?: EditFn; edited?: Set<string>;
}) {
  if (table.kind === "generic") return <GenericResults table={table} validation={validation} anomalies={anomalies} onEdit={onEdit} edited={edited} />;
  const flagged = new Set((validation.issues || []).map((i) => i.location));
  const items = table.line_items || [];
  const fmt = (v?: number) => (v == null ? "" : String(v));
  /** An invoice number a reviewer can correct. key: "line:i:field" or "total:field". */
  const cell = (key: string, where: string, value: number | undefined, extra: { score?: number; flag?: boolean; cls?: string } = {}) => (
    <Editable value={fmt(value)} label={where} onCommit={onEdit && ((v) => onEdit(key, where, fmt(value), v))}>
      <Num value={value} {...extra} edited={edited.has(key)} />
    </Editable>
  );

  return (
    <div className="data">
      <div className="data-h">
        <span className="v">{table.vendor || "Invoice"}</span>
        <span className="n tnum">{table.invoice_no}</span>
      </div>
      <div className="data-b">
        <table className="inv">
          <thead>
            <tr>
              <th>Description</th>
              <th className="r">Qty</th>
              <th className="r">Unit Price</th>
              <th className="r">Line Total</th>
            </tr>
          </thead>
          <tbody>
            {items.map((r, i) => {
              const bad = flagged.has(`line_items[${i}]`);
              const c = r.confidence || {};
              return (
                <tr key={i} className={bad ? "bad" : undefined}>
                  <td className="desc">{r.description}</td>
                  <td className="r">{cell(`line:${i}:qty`, `Line ${i + 1} qty`, r.qty, { score: c.qty })}</td>
                  <td className="r">{cell(`line:${i}:unit_price`, `Line ${i + 1} unit price`, r.unit_price, { score: c.unit_price })}</td>
                  <td className="r">{cell(`line:${i}:line_total`, `Line ${i + 1} line total`, r.line_total, { score: c.line_total, flag: bad })}</td>
                </tr>
              );
            })}
          </tbody>
          <tfoot className="totals">
            <tr>
              <td className="r lbl" colSpan={3}>Subtotal</td>
              <td className="r">{cell("total:subtotal", "Subtotal", table.subtotal, { flag: flagged.has("subtotal") })}</td>
            </tr>
            <tr>
              <td className="r lbl" colSpan={3}>Tax</td>
              <td className="r">{cell("total:tax", "Tax", table.tax ?? 0)}</td>
            </tr>
            <tr className="grand">
              <td className="r lbl" colSpan={3}>Grand Total</td>
              <td className="r">{cell("total:grand_total", "Grand total", table.grand_total, { flag: flagged.has("grand_total"), cls: "g" })}</td>
            </tr>
          </tfoot>
        </table>
      </div>
    </div>
  );
}

/* ---------- anomalies and insights ---------- */

export function AnalyticsPanel({ analytics, reviewed }: { analytics?: Analytics; reviewed?: boolean }) {
  if (!analytics || (!analytics.anomalies.length && !analytics.insights.length)) return null;
  const { anomalies, insights } = analytics;
  const provisional = !reviewed && insights.some((i) => i.provisional);
  return (
    <div className="review info">
      {anomalies.length > 0 && (
        <>
          <div className="review-t odd-t">Worth a look ({anomalies.length})</div>
          <ul className="review-l">{anomalies.map((a, i) => <li key={i}>{a.message}</li>)}</ul>
          <p className="review-hint">Unusual, not necessarily wrong. Compare with the source document.</p>
        </>
      )}
      {insights.length > 0 && (
        <div className={anomalies.length ? "corr" : undefined}>
          <div className="review-t">Insights</div>
          {provisional && (
            <p className="review-hint">Insights marked “provisional” rely on numbers that still need checking.</p>
          )}
          <ul className="review-l">
            {insights.map((x, i) => (
              <li key={i}>
                {x.text}{!reviewed && x.provisional && <span className="prov">provisional</span>}
                <div className="formula num">{x.formula}</div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/* ---------- human review ---------- */

const REVIEW_TEXT: Record<string, { title: string; cls: string }> = {
  verified: { title: "Verified automatically", cls: "ok" },
  needs_review: { title: "Needs review", cls: "warn" },
  unverified: { title: "Not verifiable", cls: "info" },
  corrected: { title: "Verified after correction", cls: "warn" },
  reviewed: { title: "Reviewed", cls: "ok" },
};

export function ReviewPanel({ review, unusual = 0, reviewed, corrections, checking, error, onMarkReviewed, onDownload }: {
  review?: Review; unusual?: number; reviewed?: boolean; corrections: Correction[]; checking: boolean; error?: string | null;
  onMarkReviewed: (v: boolean) => void; onDownload: (fmt: "json" | "csv") => void;
}) {
  if (!review) return null;
  const n = corrections.length;
  // Passing only because a person corrected it is not "automatic": they still sign off.
  const state = reviewed ? "reviewed" : review.state === "verified" && n ? "corrected" : review.state;
  const t = REVIEW_TEXT[state];
  return (
    <div className={`review ${t.cls}`} aria-live="polite">
      <div className="review-h">
        <span className="review-t">{t.title}</span>
        {checking && <span className="review-busy"><Spinner /> Re-checking…</span>}
        <span className="review-actions">
          {state === "reviewed" ? (
            <button className="btn quiet sm" onClick={() => onMarkReviewed(false)}>Undo</button>
          ) : state !== "verified" ? (
            <button className="btn sm" onClick={() => onMarkReviewed(true)} disabled={checking}>Mark as reviewed</button>
          ) : null}
        </span>
      </div>
      {state === "reviewed" ? (
        <p className="review-p">
          Signed off by the reviewer{n ? ` with ${n} correction${n > 1 ? "s" : ""}` : ""}
          {review.state === "needs_review" ? ". Note: some checks still do not pass." : "."}
        </p>
      ) : state === "verified" ? (
        <p className="review-p">
          Every check passed and every number was read confidently.{" "}
          {unusual ? `${unusual} unusual value${unusual > 1 ? "s are" : " is"} still worth a look.` : "No review needed."}
        </p>
      ) : state === "corrected" ? (
        <p className="review-p">All checks pass with your correction{n > 1 ? "s" : ""}. Mark it as reviewed to sign off.</p>
      ) : (
        <>
          <ul className="review-l">{review.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>
          <p className="review-hint">Click any number to correct it. The table is re-checked straight away.</p>
        </>
      )}
      {error && <p className="review-err" role="alert">{error}</p>}
      {n > 0 && (
        <div className="corr">
          <div className="corr-h">Corrections ({n})</div>
          <ul>
            {corrections.map((c) => (
              <li key={c.key}><span className="corr-w">{c.where}</span>
                <span className="num">{c.from || "—"}</span> → <b className="num">{c.to}</b></li>
            ))}
          </ul>
        </div>
      )}
      <div className="review-dl">
        <span>Download {n ? "corrected " : ""}table:</span>
        <button className="link" onClick={() => onDownload("csv")}>CSV</button>
        <button className="link" onClick={() => onDownload("json")}>JSON</button>
      </div>
    </div>
  );
}

/* ---------- table picker (documents with several tables) ---------- */

function itemName(it: Item, i: number): string {
  if (it.table.kind !== "generic") return "Invoice";
  const first = it.table.cells.flat().map((s) => s.toLowerCase()).join(" ");
  if (first.includes("assets") && first.includes("liabil")) return "Balance sheet";
  if (first.includes("revenue") || first.includes("profit") || first.includes("sales")) return "Profit & loss";
  if (first.includes("cash")) return "Cash flow";
  return `Table ${i + 1}`;
}

export function TablePicker({ items, selected, onSelect }: {
  items: Item[]; selected: number; onSelect: (i: number) => void;
}) {
  if (items.length < 2) return null;
  return (
    <div className="picker" role="tablist" aria-label="Tables in this document">
      {items.map((it, i) => {
        const ok = it.validation.status === "ok";
        const unchecked = ok && it.review?.state === "unverified";
        return (
          <button key={i} role="tab" aria-selected={i === selected}
            className={`pick${i === selected ? " on" : ""}`} onClick={() => onSelect(i)}>
            <span className={`pick-s ${unchecked ? "" : ok ? "ok" : "bad"}`}>{unchecked ? "?" : ok ? <IconCheck width={13} height={13} /> : <IconAlert width={13} height={13} />}</span>
            <span><b>{itemName(it, i)}</b><span className="pick-p">Page {it.page}</span></span>
          </button>
        );
      })}
    </div>
  );
}

/* ---------- confidence legend ---------- */

export function ConfidenceLegend() {
  return (
    <div className="legend">
      <span style={{ color: "var(--ink-3)" }}>Field confidence</span>
      <span><i style={{ background: "var(--ok)" }} />high</span>
      <span><i style={{ background: "var(--warn)" }} />medium</span>
      <span><i style={{ background: "var(--bad)" }} />low</span>
    </div>
  );
}

/* ---------- upload ---------- */

export function UploadDropzone({ onFile, busy }: { onFile: (f: File) => void; busy: boolean }) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [over, setOver] = useState(false);
  const pick = (f?: File | null) => { if (f) onFile(f); };
  return (
    <div
      className={`drop${over ? " over" : ""}${busy ? " busy" : ""}`}
      onClick={() => !busy && inputRef.current?.click()}
      onDragOver={(e) => { e.preventDefault(); if (!busy) setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); if (!busy) pick(e.dataTransfer.files?.[0]); }}
    >
      <div className="ic">{busy ? <Spinner /> : <IconUpload />}</div>
      <div className="t">{busy ? "Reading the document…" : "Drop a document, or click to choose a file"}</div>
      <div className="s">PDF, PNG or JPG · invoices, balance sheets, P&amp;L · every table is read, then its arithmetic is checked</div>
      <input ref={inputRef} type="file" accept="image/*,application/pdf,.pdf" hidden onChange={(e) => pick(e.target.files?.[0])} />
    </div>
  );
}

/* ---------- sample picker ---------- */

const SAMPLES = [
  { file: "clean.png", name: "Office supplies", kind: "4 line items" },
  { file: "techparts.png", name: "Electronics", kind: "4 line items" },
  { file: "error.png", name: "Furnishings", kind: "4 line items" },
  { file: "balance_sheet_clean.png", name: "Balance sheet", kind: "2 years" },
  { file: "balance_sheet_error.png", name: "Balance sheet B", kind: "2 years" },
  { file: "income_statement_error.png", name: "Profit & loss", kind: "2 years" },
  { file: "highlights_extra_digit.png", name: "Highlights", kind: "No totals" },
  { file: "annual_report_extract.pdf", thumb: "income_statement_error.png", name: "Annual report", kind: "PDF · 3 pages" },
  { file: "scanned_balance_sheet.pdf", thumb: "balance_sheet_clean.png", name: "Scanned report", kind: "PDF · scanned" },
];

export function SamplePicker({ onPick, busy }: { onPick: (f: File) => void; busy: boolean }) {
  async function choose(file: string) {
    if (busy) return;
    const blob = await fetch(`/samples/${file}`).then((r) => r.blob());
    onPick(new File([blob], file, { type: file.endsWith(".pdf") ? "application/pdf" : "image/png" }));
  }
  return (
    <div className="samples">
      <div className="samples-h">or start with a sample</div>
      <div className="sample-row">
        {SAMPLES.map((s) => (
          <button key={s.file} className="sample" onClick={() => choose(s.file)} disabled={busy}>
            <span className="thumb" style={{ backgroundImage: `url(/samples/${s.thumb ?? s.file})` }} />
            <span className="cap"><b>{s.name}</b><span>{s.kind}</span></span>
          </button>
        ))}
      </div>
    </div>
  );
}

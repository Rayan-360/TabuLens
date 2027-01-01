"use client";

import { useEffect, useId, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { findings, signOffText } from "@/lib/status";
import type { DocSummary, TableSummary } from "@/lib/types";

/* ---------- moving between states ---------- */

interface ViewTransition { ready: Promise<void>; finished: Promise<void> }

/** Change the page with a browser view transition, so things that stay (the menu marker, the
    question box) move to their new place. Without support, or with reduced motion, it just changes. */
export function transition(update: () => void): ViewTransition | null {
  const doc = document as Document & { startViewTransition?: (cb: () => void) => ViewTransition };
  if (!doc.startViewTransition || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    update();
    return null;
  }
  const t = doc.startViewTransition(() => flushSync(update));
  t.ready.catch(() => {});                                     // skipped when another one starts
  t.finished.catch(() => {});
  return t;
}

/* ---------- icons: one set, 16px, 1.5px stroke ---------- */

const PATHS = {
  alert: "M8 2.2 14.5 13.5h-13L8 2.2ZM8 6.5v3M8 11.6v.1",
  eye: "M1.5 8S4 3.8 8 3.8 14.5 8 14.5 8 12 12.2 8 12.2 1.5 8 1.5 8ZM8 9.8a1.8 1.8 0 1 0 0-3.6 1.8 1.8 0 0 0 0 3.6Z",
  spike: "M1.5 11.5h3.2L7.5 3l2.6 8.5h4.4",
  pencil: "m10.8 2.7 2.5 2.5-7.6 7.6-3.2.7.7-3.2 7.6-7.6Z",
  sum: "M12 3.5H4.2L8.4 8l-4.2 4.5H12",
  lock: "M3.5 7.2h9v6.3h-9zM5.3 7V5a2.7 2.7 0 0 1 5.4 0v2",
  close: "m4 4 8 8M12 4l-8 8",
  plus: "M8 3.2v9.6M3.2 8h9.6",
  minus: "M3.2 8h9.6",
  next: "m6 3.5 4.5 4.5L6 12.5",
  expand: "M9.5 2.5h4v4M13.2 2.8 9 7M6.5 13.5h-4v-4M2.8 13.2 7 9",
  file: "M3.5 1.8h5.8l3.2 3.2v9.2h-9zM9 2v3.3h3.3",
  list: "M2.5 4h11M2.5 8h11M2.5 12h7",
  chart: "M2.5 13.5h11M4.5 13.5V9M8 13.5V3M11.5 13.5V6",
  ask: "M2.2 3h11.6v7.8H7.6l-3.2 2.6v-2.6H2.2z",
  person: "M8 7.8a2.6 2.6 0 1 0 0-5.2 2.6 2.6 0 0 0 0 5.2ZM2.8 13.6a5.2 5.2 0 0 1 10.4 0",
  light: "M8 10.8a2.8 2.8 0 1 0 0-5.6 2.8 2.8 0 0 0 0 5.6ZM8 1.5v1.3M8 13.2v1.3M1.5 8h1.3M13.2 8h1.3M3.4 3.4l.9.9M11.7 11.7l.9.9M3.4 12.6l.9-.9M11.7 4.3l.9-.9",
  replay: "M3 8a5 5 0 1 0 1.6-3.7M3 2.5v3h3",
  mono: "M8 14A6 6 0 1 0 8 2a6 6 0 0 0 0 12ZM8 2v12M8 5h5M8 8h6M8 11h5",
  dark: "M13.3 9.7A5.8 5.8 0 0 1 6.3 2.7a5.8 5.8 0 1 0 7 7Z",
} as const;
export type IconName = keyof typeof PATHS;

/** Decorative unless it has a label. */
export function Icon({ name, className = "", label }: { name: IconName; className?: string; label?: string }) {
  return (
    <svg className={`icon ${className}`} viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor"
      strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"
      {...(label ? { role: "img", "aria-label": label } : { "aria-hidden": true })}>
      <path d={PATHS[name]} />
    </svg>
  );
}

/** The mark: figures added up, ruled off with the accountant's double line. */
export function Mark() {
  return (
    <svg className="mark" viewBox="0 0 24 24" width="24" height="24" aria-hidden="true">
      <path d="M10 4h9M6 8.5h13" className="rows" />
      <path d="M4 14h15" className="total" />
      <path d="M4 18h15M4 21h15" className="rule" />
    </svg>
  );
}

export type DownloadFormat = "json" | "csv" | "excel" | "file";

/* ---------- theme ---------- */

type Theme = "light" | "dark";
export const THEME_KEY = "tabulens-theme";
export const STYLE_KEY = "tabulens-style";

/** The new colours open out from the control that was pressed. */
function reveal(from: HTMLElement, update: () => void) {
  const root = document.documentElement;
  root.classList.add("retheming");
  const t = transition(update);
  if (!t) { root.classList.remove("retheming"); return; }
  const box = from.getBoundingClientRect();
  const x = box.left + box.width / 2, y = box.top + box.height / 2;
  const r = Math.hypot(Math.max(x, window.innerWidth - x), Math.max(y, window.innerHeight - y));
  t.ready.then(() => {
    root.animate({ clipPath: [`circle(0 at ${x}px ${y}px)`, `circle(${r}px at ${x}px ${y}px)`] },
      { duration: 480, easing: "cubic-bezier(.16, 1, .3, 1)", pseudoElement: "::view-transition-new(root)" });
  }).catch(() => {});
  t.finished.catch(() => {}).then(() => root.classList.remove("retheming"));
}

function remember(key: string, value: string | null) {
  try {
    if (value === null) localStorage.removeItem(key);
    else localStorage.setItem(key, value);
  } catch { /* storage is blocked: the choice lasts until the page is closed */ }
}

export function ThemeSwitch() {
  const [theme, setTheme] = useState<Theme | null>(null);      // unknown until the browser is asked
  const [mono, setMono] = useState(true);
  useEffect(() => {
    const now = document.documentElement.dataset.theme;
    // Nothing chosen yet: the page follows the computer, so show which one that is.
    setTheme(now === "light" || now === "dark" ? now : window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    setMono(document.documentElement.dataset.style !== "slate");
  }, []);
  function choose(from: HTMLElement, next: Theme) {
    remember(THEME_KEY, next);
    reveal(from, () => {
      setTheme(next);
      document.documentElement.dataset.theme = next;
    });
  }
  function toggleMono(from: HTMLElement) {
    const next = !mono;
    remember(STYLE_KEY, next ? null : "slate");
    reveal(from, () => {
      setMono(next);
      if (next) delete document.documentElement.dataset.style;
      else document.documentElement.dataset.style = "slate";
    });
  }
  return (
    <div className="looks">
      <button type="button" className="mono-btn" aria-pressed={mono} title="Mono: black and white colours"
        onClick={(e) => toggleMono(e.currentTarget)}><Icon name="mono" />Mono</button>
      <div className="themes" role="group" aria-label="Light or dark">
        {(["light", "dark"] as const).map((t) => (
          <button key={t} type="button" aria-pressed={theme === t} aria-label={`${t[0].toUpperCase()}${t.slice(1)} theme`}
            title={`${t[0].toUpperCase()}${t.slice(1)} theme`} onClick={(e) => choose(e.currentTarget, t)}>
            <Icon name={t} />
          </button>
        ))}
      </div>
    </div>
  );
}

/* ---------- confirmation ---------- */

/** A real modal dialog: focus stays inside, Escape cancels, and Cancel has focus first. */
export function ConfirmDialog({ title, action, danger, busy, onConfirm, onCancel, children }: {
  title: string; action: string; danger?: boolean; busy?: boolean;
  onConfirm: () => void; onCancel: () => void; children: React.ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const back = document.activeElement as HTMLElement | null;
    const el = ref.current;
    if (el && !el.open) el.showModal();
    return () => { el?.close(); back?.focus?.(); };
  }, []);
  return (
    <dialog ref={ref} aria-labelledby={id} onCancel={(e) => { e.preventDefault(); if (!busy) onCancel(); }}>
      <h2 id={id}>{title}</h2>
      {children}
      <div className="actions">
        <button type="button" className="btn quiet" autoFocus disabled={busy} onClick={onCancel}>Cancel</button>
        <button type="button" className={`btn${danger ? " danger" : ""}`} disabled={busy} onClick={onConfirm}>{action}</button>
      </div>
    </dialog>
  );
}

/* ---------- loading ---------- */

export function Skeleton({ rows = 4 }: { rows?: number }) {
  return (
    <div className="skeleton" role="status" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => <i key={i} style={{ width: `${88 - (i % 3) * 16}%` }} />)}
    </div>
  );
}

/* ---------- add a document ---------- */

export function Upload({ onFile, reading }: { onFile: (f: File) => void; reading: string | null }) {
  const [over, setOver] = useState(false);
  if (reading) {
    return (
      <div className="drop reading" role="status">
        <span className="scan" aria-hidden="true"><i /><i /><i /><i /><i /><b /></span>
        <strong>Reading {reading}</strong>
        <p>Scanned pages take longer. Wait until this finishes before asking a question.</p>
      </div>
    );
  }
  return (
    <label className={`drop${over ? " over" : ""}`}
      onPointerMove={(e) => {                                   // ruled paper shows up around the pointer
        const box = e.currentTarget.getBoundingClientRect();
        e.currentTarget.style.setProperty("--x", `${e.clientX - box.left}px`);
        e.currentTarget.style.setProperty("--y", `${e.clientY - box.top}px`);
      }}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files?.[0]; if (f) onFile(f); }}>
      <input type="file" className="sr" accept="image/png,image/jpeg,application/pdf,.pdf,.png,.jpg,.jpeg"
        onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) onFile(f); }} />
      <Icon name="file" />
      <strong>Choose a file or drop it here</strong>
      <span>PDF, PNG or JPG, up to 25 MB. The first 20 pages are read.</span>
    </label>
  );
}

const SAMPLES = [
  { file: "annual_report_extract.pdf", thumb: "balance_sheet_error.png", name: "Annual report", about: "PDF with two tables. Each has a wrong number." },
  { file: "error.png", name: "Furnishings invoice", about: "One line doesn’t add up." },
  { file: "highlights_extra_digit.png", name: "Financial highlights", about: "No totals to check, and one unusual value." },
  { file: "balance_sheet_clean.png", name: "Balance sheet", about: "Image. Its totals add up." },
  { file: "balance_sheet_error.png", name: "Balance sheet with an error", about: "Image. One total doesn’t add up." },
  { file: "income_statement_error.png", name: "Profit & loss", about: "Image. Net profit is wrong." },
  { file: "scanned_balance_sheet.pdf", thumb: "balance_sheet_clean.png", name: "Scanned balance sheet", about: "Scanned PDF, read from the picture." },
  { file: "clean.png", name: "Office supplies invoice", about: "Its totals add up." },
  { file: "techparts.png", name: "Electronics invoice", about: "Its totals add up." },
];

type SampleProps = { onFile: (f: File) => void; disabled: boolean; onError: (message: string) => void };

async function openSample(file: string, { onFile, onError }: SampleProps) {
  try {
    const res = await fetch(`/samples/${file}`);
    if (!res.ok) throw new Error();
    onFile(new File([await res.blob()], file, { type: file.endsWith(".pdf") ? "application/pdf" : "image/png" }));
  } catch {
    onError("That sample couldn’t be opened. Reload the page and try again.");
  }
}

/** One real check, drawn step by step. The figures are from page 2 of the annual report sample. */
export function ProofDemo(props: SampleProps) {
  const [run, setRun] = useState(0);
  return (
    <section className="demo" aria-label="Example of a check">
      <header>
        <h2>Annual report sample <span>page 2</span></h2>
        <button type="button" className="icon-btn" aria-label="Replay the example" onClick={() => setRun(run + 1)}><Icon name="replay" /></button>
      </header>
      <div key={run} className="demo-body">
        <ul>
          <li><span>Cash and equivalents</span><b className="num">1,250</b></li>
          <li><span>Trade receivables</span><b className="num">2,340</b></li>
          <li><span>Inventories</span><b className="num">1,680</b></li>
        </ul>
        <p className="demo-sum"><span>These rows add up to</span><b className="num">5,270</b></p>
        <p className="demo-total"><span>The report says</span><b className="num">5,450</b></p>
        <p className="demo-diff fail"><span><Icon name="alert" /> Check fails. Difference</span><b className="num">180</b></p>
      </div>
      <footer>
        <p>One or more of these numbers may be wrong. Compare them with the source.</p>
        <button type="button" className="text-btn" disabled={props.disabled}
          onClick={() => openSample("annual_report_extract.pdf", props)}>Open this sample</button>
      </footer>
    </section>
  );
}

export function Samples(props: SampleProps) {
  const row = (s: (typeof SAMPLES)[number]) => (
    <li key={s.file}>
      <button type="button" disabled={props.disabled} onClick={() => openSample(s.file, props)}>
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={`/samples/${s.thumb ?? s.file}`} alt="" width={44} height={52} loading="lazy" />
        <span><strong>{s.name}</strong><span>{s.about}</span></span>
        <Icon name="next" />
      </button>
    </li>
  );
  return (
    <section className="samples" aria-labelledby="samples-h">
      <h2 id="samples-h">Try a sample</h2>
      <ul className="cards">{SAMPLES.slice(0, 3).map(row)}</ul>
      <details className="more">
        <summary>More samples <span>{SAMPLES.length - 3}</span></summary>
        <ul>{SAMPLES.slice(3).map(row)}</ul>
      </details>
    </section>
  );
}

/* ---------- saved documents ---------- */

export const FILTERS = [
  { id: "open", name: "Not signed off", match: (t: TableSummary) => !t.reviewed, none: "Every table is signed off." },
  { id: "all", name: "All", match: () => true, none: "No documents yet." },
  { id: "signed", name: "Signed off", match: (t: TableSummary) => t.reviewed, none: "No tables are signed off yet." },
  { id: "signed-failed", name: "Signed off with failures", match: (t: TableSummary) => t.reviewed && t.failed > 0,
    none: "No signed-off tables have failed checks." },
] as const;
export type FilterId = (typeof FILTERS)[number]["id"];

const when = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

export function TableLink({ doc, t, name }: { doc: DocSummary; t: TableSummary; name?: string }) {
  return (
    <a className="table-link" href={`#/doc/${doc.id}/${t.index}`}>
      <span className="what">{name ?? `Table ${t.index + 1}`} <span>page {t.page}</span></span>
      <span className="found">
        {findings(t).map((f) => (
          <span key={f.text} className={f.tone}>{f.tone !== "plain" && <Icon name={f.tone === "fail" ? "alert" : "eye"} />}{f.text}</span>
        ))}
      </span>
      <span className={`signed${t.reviewed && t.failed ? " fail" : ""}`}>{t.reviewed && <Icon name="lock" />}{signOffText(t)}</span>
      <Icon name="next" />
    </a>
  );
}

/** Most urgent first: failed checks, then anything else needing a person. */
const urgency = (tables: TableSummary[]) => Math.max(0, ...tables.map((t) => (t.failed ? 2 : t.waiting ? 1 : 0)));

export function Documents({ docs, filter, onDelete }: {
  docs: DocSummary[]; filter: FilterId; onDelete: (id: string) => Promise<void>;
}) {
  const [doomed, setDoomed] = useState<DocSummary | null>(null);
  const [deleting, setDeleting] = useState(false);
  const active = FILTERS.find((f) => f.id === filter)!;
  const every = docs.flatMap((d) => d.summaries);
  const groups = docs.map((d) => ({ d, tables: d.summaries.filter(active.match) })).filter((g) => g.tables.length);
  if (filter === "open") groups.sort((a, b) => urgency(b.tables) - urgency(a.tables));      // stable: newest first within a level

  return (
    <>
      <nav className="tabs" aria-label="Filter tables">
        {FILTERS.map((f) => (
          <a key={f.id} href={`#/documents/${f.id}`} aria-current={f.id === filter ? "page" : undefined}>
            {f.name} <span>{every.filter(f.match).length}</span>
          </a>
        ))}
      </nav>
      {!groups.length ? (
        <div className="empty">
          <p>{docs.length ? active.none : "No documents yet."}</p>
          {!docs.length && <a className="btn" href="#/">Add a document</a>}
        </div>
      ) : (
        <ul className="docs">
          {groups.map(({ d, tables }) => (
            <li key={d.id}>
              <header>
                <div>
                  <h2><a href={`#/doc/${d.id}`}>{d.name}</a></h2>
                  <p>{when(d.created_at)} · {d.pages_total} page{d.pages_total === 1 ? "" : "s"}</p>
                </div>
                <button type="button" className="text-btn quiet" aria-label={`Delete ${d.name}`} onClick={() => setDoomed(d)}>Delete</button>
              </header>
              {tables.map((t) => <TableLink key={t.index} doc={d} t={t} />)}
            </li>
          ))}
        </ul>
      )}
      {doomed && (
        <ConfirmDialog title={`Delete ${doomed.name}?`} danger busy={deleting} action={deleting ? "Deleting…" : "Delete permanently"}
          onCancel={() => setDoomed(null)}
          onConfirm={async () => {
            setDeleting(true);
            try { await onDelete(doomed.id); } finally { setDeleting(false); setDoomed(null); }
          }}>
          <p>This permanently deletes the saved file, its {doomed.tables === 1 ? "table" : `${doomed.tables} tables`}, and every correction and sign-off. You can’t undo this.</p>
        </ConfirmDialog>
      )}
    </>
  );
}

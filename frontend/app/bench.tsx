"use client";

// The document workspace: the source page beside the table read from it, with one
// list of problems and one place that explains, and corrects, the selected number.

import { useEffect, useMemo, useRef, useState } from "react";
import { excelUrl, fileUrl } from "@/lib/api";
import {
  LINE_FIELDS, TOTAL_FIELDS, cellLabel, coverageText, factsOf, findings, isShaded, nameState, pageMarks, signOffText, tableState,
  type CellState, type Mark, type Problem, type TableState, rowLabel } from "@/lib/status";
import type { Doc, Item } from "@/lib/types";
import { ConfirmDialog, Icon, type IconName } from "./components";

const PROBLEM: Record<Problem["kind"], { icon: IconName; tone: string; name: string }> = {
  failed: { icon: "alert", tone: "fail", name: "Check fails" },
  low: { icon: "eye", tone: "warn", name: "Hard to read" },
  unusual: { icon: "spike", tone: "warn", name: "Unusual" },
};

export function tableName(it: Item, i: number): string {
  if (it.table.kind !== "generic") return "Invoice";
  const text = it.table.cells.flat().join(" ").toLowerCase();
  if (text.includes("assets") && text.includes("liabil")) return "Balance sheet";
  if (/revenue|profit/.test(text)) return "Profit & loss";
  return `Table ${i + 1}`;
}

/* ---------- one grid for every kind of table ---------- */

interface GridRow { id: string; kind: "section" | "detail" | "total"; label: string; nameKey?: string; keys: (string | null)[] }
interface Grid { head: string[][]; rows: GridRow[]; columns: number }

const UNIT_OR_DATE = /year|ended|months|quarter|thousands|millions|billions|except|fiscal|as (of|at)|period/i;

export function gridOf(item: Item, s: TableState): Grid {
  const t = item.table;
  if (t.kind !== "generic") {
    const rows: GridRow[] = (t.line_items || []).map((l, i) => ({
      id: `line:${i}`, kind: "detail", label: l.description || `Line ${i + 1}`, nameKey: `line:${i}:description`, keys: LINE_FIELDS.map((f) => `line:${i}:${f}`),
    }));
    const names = { subtotal: "Subtotal", tax: "Tax", grand_total: "Grand total" };
    for (const f of TOTAL_FIELDS) {
      if (f === "grand_total") (t.extras || []).forEach((x, i) =>
        rows.push({ id: `extra:${i}`, kind: "total", label: x.label, nameKey: `extra:${i}:label`, keys: [null, null, `extra:${i}:amount`] }));
      rows.push({ id: f, kind: "total", label: names[f], keys: [null, null, `total:${f}`] });
    }
    return { head: [["Description", "Quantity", "Unit price", "Line total"]], rows, columns: 3 };
  }
  const layout = item.validation.layout;
  if (!layout) return { head: [], rows: [], columns: 0 };
  const { header_rows, label_col, numeric_cols, row_kinds } = layout;
  const pick = (row: string[]) => [row[label_col] || "", ...numeric_cols.map((c) => row[c] || "")];
  const head = t.cells.slice(0, header_rows).map(pick);
  const rows: GridRow[] = [];
  // A section name straight under the column names ("Current assets") is counted as a
  // heading row by the layout. It belongs with the rows it introduces.
  const last = head[head.length - 1];
  if (head.length > 1 && last[0].trim() && last.slice(1).every((x) => !x.trim()) && !UNIT_OR_DATE.test(last[0])) {
    head.pop();
    rows.push({ id: "first", kind: "section", label: last[0], keys: numeric_cols.map(() => null) });
  }
  t.cells.slice(header_rows).forEach((row, i) => {
    const r = header_rows + i;
    const kind = row_kinds[String(r)];
    if (!kind && row.every((x) => !x.trim())) return;
    rows.push({
      id: String(r), kind: kind === "total" ? "total" : kind === "section" ? "section" : "detail",
      label: rowLabel(row, layout), nameKey: `${r}:${label_col}`, keys: numeric_cols.map((c) => (s.cells.has(`${r}:${c}`) ? `${r}:${c}` : null)),
    });
  });
  return { head, rows, columns: numeric_cols.length };
}

/** Invoice values are stored as plain numbers; printed values are shown exactly as printed. */
export function shown(item: Item, key: string, value: string): string {
  if (item.table.kind === "generic" || /:(description|label)$/.test(key) || !value || Number.isNaN(Number(value))) return value;
  return Number(value).toLocaleString("en-US", { minimumFractionDigits: key.endsWith(":qty") ? 0 : 2, maximumFractionDigits: 6 });
}

function DataTable({ item, s, selected, onSelect, tableRef }: {
  item: Item; s: TableState; selected: string | null; onSelect: (key: string, again: boolean) => void;
  tableRef: React.RefObject<HTMLTableElement>;
}) {
  const grid = useMemo(() => gridOf(item, s), [item, s]);
  const cell = selected ? s.cells.get(selected) : undefined;
  const uses = new Set(cell?.proofs.flatMap((p) => p.uses || []));
  const totals = new Set(cell?.usedBy.map((u) => u.key).filter((k) => k !== selected));
  const first = grid.rows.flatMap((r) => r.keys).find(Boolean);
  const tabStop = selected ?? first;
  const shadedAt = (i: number, j: number) => isShaded(s, grid.rows[i]?.keys[j] ?? null);

  if (!grid.rows.length) return <p className="empty">This table’s layout couldn’t be worked out. Compare it with the source.</p>;

  function onKeyDown(e: React.KeyboardEvent) {
    const step = ({ ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] } as Record<string, number[]>)[e.key];
    const from = (e.target as HTMLElement).closest<HTMLElement>("[data-i]");
    if (!step || !from) return;
    e.preventDefault();
    let i = Number(from.dataset.i), j = Number(from.dataset.j);
    for (;;) {
      i += step[0]; j += step[1];
      if (i < 0 || j < -1 || i >= grid.rows.length || j >= grid.columns) return;
      const to = tableRef.current?.querySelector<HTMLElement>(`[data-i="${i}"][data-j="${j}"]`);
      if (to) { to.focus(); return; }
    }
  }

  return (
    <div className="scroll" role="region" aria-label="Numbers read from the document">
      <table className="grid" ref={tableRef} onKeyDown={onKeyDown}>
        <thead>
          {grid.head.map((row, h) => (
            <tr key={h} style={{ "--head": h } as React.CSSProperties}>
              {row.map((text, c) => (
                <th key={c} scope="col" className={c ? "n" : "l"}>{text || (c ? "" : <span className="sr">Row</span>)}</th>
              ))}
            </tr>
          ))}
        </thead>
        <tbody>
          {grid.rows.map((row, i) => (
            <tr key={row.id} className={row.kind}>
              <th scope="row" className={`l${row.nameKey && row.nameKey === selected ? " sel" : ""}`}>
                {row.nameKey ? (
                  <button type="button" data-i={i} data-j={-1} data-key={row.nameKey} tabIndex={row.nameKey === selected ? 0 : -1}
                    aria-pressed={row.nameKey === selected} onClick={() => onSelect(row.nameKey!, row.nameKey === selected)}>
                    {nameState(item, row.nameKey)?.original != null && <Icon name="pencil" label="Corrected" />}
                    {row.label || <span className="sr">Unnamed row</span>}
                  </button>
                ) : row.label || <span className="sr">Unnamed row</span>}
              </th>
              {row.keys.map((key, j) => {
                const c = key ? s.cells.get(key) : undefined;
                if (!c) return <td key={j} />;
                const shade = shadedAt(i, j);
                const cls = ["n", shade && "shade",
                  shade && !shadedAt(i - 1, j) && "e-t", shade && !shadedAt(i + 1, j) && "e-b",
                  shade && !shadedAt(i, j - 1) && "e-l", shade && !shadedAt(i, j + 1) && "e-r",
                  c.failed.length && "fail", uses.has(c.key) && "used", totals.has(c.key) && "sum",
                  c.key === selected && "sel", c.key === selected && uses.size > 0 && "proved"].filter(Boolean).join(" ");
                return (
                  <td key={j} className={cls}>
                    {/* Keyed by the selection, so Proof view draws itself again each time. */}
                    {uses.has(c.key) && <i key={selected} className="bracket" aria-hidden="true" />}
                    <button type="button" data-i={i} data-j={j} data-key={c.key} tabIndex={c.key === tabStop ? 0 : -1}
                      aria-pressed={c.key === selected} aria-label={cellLabel(c)} onClick={() => onSelect(c.key, c.key === selected)}>
                      {c.failed.length > 0 && <Icon name="alert" className="fail" />}
                      {c.low !== null && <Icon name="eye" className="warn" />}
                      {c.unusual.length > 0 && <Icon name="spike" className="warn" />}
                      {c.original !== null && <Icon name="pencil" />}
                      <span>{shown(item, c.key, c.value) || "–"}</span>
                    </button>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ---------- the selected number ---------- */

function Editor({ cell, isName, saving, onSave, inputRef }: {
  cell: CellState; isName: boolean; saving: boolean; onSave: (value: string) => void; inputRef: React.RefObject<HTMLInputElement>;
}) {
  const [draft, setDraft] = useState(cell.value);
  const value = draft.trim();
  const changed = value !== "" && value !== cell.value;
  return (
    <form className={isName ? "editor name" : "editor"} onSubmit={(e) => { e.preventDefault(); if (changed && !saving) onSave(value); }}>
      <label>
        <span>{isName ? "Name in the source" : "Value in the source"}</span>
        <input ref={inputRef} value={draft} maxLength={isName ? 300 : 40} readOnly={saving} autoComplete="off" spellCheck={false}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); setDraft(cell.value); } }} />
      </label>
      <button className="btn" disabled={!changed || saving}>{saving ? "Saving…" : isName ? "Save name" : "Save value"}</button>
      {cell.original !== null && cell.original !== "" && (
        <button type="button" className="text-btn" disabled={saving} onClick={() => onSave(cell.original!)}>
          Put back {cell.original}
        </button>
      )}
    </form>
  );
}

function Evidence({ item, s, cell, saving, notice, error, onSelect, onSave, onClose, inputRef }: {
  item: Item; s: TableState; cell: CellState | undefined; saving: boolean; notice: string | null; error: string | null;
  onSelect: (key: string) => void; onSave: (value: string) => void; onClose: () => void;
  inputRef: React.RefObject<HTMLInputElement>;
}) {
  const messages = (
    <div aria-live="polite">
      {error && <p className="fail" role="alert"><Icon name="alert" /> Not saved. {error}</p>}
      {notice && !error && <p className="notice">{notice}</p>}
    </div>
  );
  if (!cell) {
    return (
      <div className="evidence idle">
        {messages}
        <p>Select a number to see how it was checked{item.reviewed ? "." : ", or to correct it. Select a row’s name to correct that."}</p>
      </div>
    );
  }
  const g = item.table.kind === "generic" ? item.table.confidence?.[Number(cell.key.split(":")[0])]?.[Number(cell.key.split(":")[1])] : undefined;
  const isName = !s.cells.has(cell.key);
  const causes = cell.fix ? [] : cell.causes;
  const link = (key: string) => {
    const c = s.cells.get(key);
    return c && (
      <li key={key}><button type="button" className="text-btn" onClick={() => onSelect(key)}>{c.where}</button>
        <span className="num">{shown(item, key, c.value)}</span></li>
    );
  };
  return (
    <section className="evidence" aria-label={isName ? "Selected name" : "Selected number"}>
      <header>
        <h2>{cell.where}</h2>
        <strong className="num">{shown(item, cell.key, cell.value) || "Not read"}</strong>
        <button type="button" className="icon-btn" aria-label="Close" onClick={onClose}><Icon name="close" /></button>
      </header>
      <div className="why">
        {cell.failed.map((text, i) => <p key={i} className="fail"><Icon name="alert" /> {text}</p>)}
        {cell.fix && (
          <div className="fix">
            <p>The failed check would pass if this were <b className="num">{cell.fix}</b>, not <b className="num">{cell.value}</b>.
              Look at the source. If it also says {cell.value}, the mistake is in the document, so keep the number as it is.</p>
            {!item.reviewed && <button type="button" className="btn" disabled={saving} onClick={() => onSave(cell.fix!)}>Use {cell.fix}</button>}
          </div>
        )}
        {cell.failed.length > 0 && !cell.fix && <p>One or more numbers in this calculation may be wrong. Compare with the source.</p>}
        {causes.length > 0 && (
          <div className="proof">
            <p>{causes[0].likely ? "Compare this number with the source first:" : "Any one of these changes would explain the difference. Compare them with the source:"}</p>
            <ul>{(causes[0].likely ? causes.slice(0, 1) : causes).map((x) => (
              <li key={`${x.key} ${x.to}`}><button type="button" className="text-btn" onClick={() => onSelect(x.key)}>{s.cells.get(x.key)?.where}</button>
                <span className="num">{x.from} → {x.to}?</span></li>
            ))}</ul>
          </div>
        )}
        {cell.low !== null && <p className="warn"><Icon name="eye" /> Hard to read ({Math.round(cell.low * 100)}% reading confidence).</p>}
        {cell.unusual.map((text, i) => <p key={i} className="warn"><Icon name="spike" /> {text} Unusual values can be correct.</p>)}
        {cell.original !== null && <p><Icon name="pencil" /> Corrected. It was first read as <b className="num">{cell.original || "nothing"}</b>.</p>}
        {cell.proofs.map((p, i) => (
          <div key={i} className="proof">
            <p><Icon name="sum" /> Adds up: {p.rule}.</p>
            {p.uses && <ul>{p.uses.map(link)}</ul>}
          </div>
        ))}
        {cell.usedBy.map((u, i) => (
          <p key={i}><Icon name="sum" /> {u.key === cell.key ? <>Adds up: {u.rule}.</> : (
            <>Adds up with <button type="button" className="text-btn" onClick={() => onSelect(u.key)}>{s.cells.get(u.key)?.where}</button>.</>
          )}</p>
        ))}
        {isShaded(s, cell.key) && <p>Not checked. Compare it with the source.</p>}
        {item.table.source !== "pdf-text" && cell.original === null && cell.low === null && g !== undefined && cell.value &&
          <p className="quiet">Reading confidence: {Math.round(g * 100)}%</p>}
      </div>
      {item.reviewed
        ? <p className="quiet"><Icon name="lock" /> Locked. Undo the sign-off to change this {isName ? "name" : "number"}.</p>
        : <Editor key={cell.key + cell.value} cell={cell} isName={isName} saving={saving} onSave={onSave} inputRef={inputRef} />}
      {messages}
    </section>
  );
}

/* ---------- the source page ---------- */

const PREVIEW_WIDTH = 1100;      // previews of wider pages are reduced to this (backend document.py)

/** The part of the page that holds the table, as fractions; null when it can't be worked out. */
function cropOf(item: Item, image: { w: number; h: number } | null): [number, number, number, number] | null {
  const t = item.table;
  let box = t.bbox_norm;
  // Older records hold only full-size pixels, which fit the preview only if it wasn't reduced.
  if (!box && t.bbox && image && image.w < PREVIEW_WIDTH) {
    box = [t.bbox[0] / image.w, t.bbox[1] / image.h, t.bbox[2] / image.w, t.bbox[3] / image.h];
  }
  if (box?.length !== 4 || !(box[0] < box[2] && box[1] < box[3])) return null;
  // Room for the units and headings above, and for an invoice's totals below.
  const below = t.kind === "generic" ? 0.03 : 0.3;
  return [Math.max(0, box[0] - 0.06), Math.max(0, box[1] - 0.1), Math.min(1, box[2] + 0.06), Math.min(1, box[3] + below)];
}

export function SourcePane({ item, image, name, marks = [] }: {
  item: Item; image: string | undefined; name: string; marks?: Mark[];
}) {
  const [size, setSize] = useState<{ w: number; h: number } | null>(null);
  const [whole, setWhole] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [tall, setTall] = useState(false);
  const ref = useRef<HTMLImageElement>(null);
  const paperRef = useRef<HTMLDivElement>(null);
  const measure = () => {
    const el = ref.current;
    if (el?.complete && el.naturalWidth) setSize({ w: el.naturalWidth, h: el.naturalHeight });
  };
  // Keep the selected number's outline in view when the picture is zoomed or scrolled.
  const chosen = marks.find((m) => m.selected)?.key;
  useEffect(() => {
    const paper = paperRef.current, mark = paper?.querySelector<HTMLElement>(".spot.on");
    if (!paper || !mark) return;
    const p = paper.getBoundingClientRect(), m = mark.getBoundingClientRect();
    if (m.top < p.top || m.bottom > p.bottom) paper.scrollTop += m.top - p.top - p.height / 2;
    if (m.left < p.left || m.right > p.right) paper.scrollLeft += m.left - p.left - p.width / 2;
  }, [chosen, zoom, whole, size]);
  useEffect(measure, [image]);                       // it may have loaded before React attached onLoad
  if (!image) return <div className="source"><p className="empty">No picture of this page was saved.</p></div>;

  const found = cropOf(item, size);
  const crop = whole ? null : found;
  const [x0, y0, x1, y1] = crop ?? [0, 0, 1, 1];
  return (
    <section className={`source${tall ? " tall" : ""}`} aria-label="Source page">
      <header>
        <h2>Source <span>page {item.page}</span></h2>
        <div className="tools">
          {found && <button type="button" className="text-btn" aria-pressed={whole} onClick={() => setWhole(!whole)}>{whole ? "Table only" : "Whole page"}</button>}
          <button type="button" className="icon-btn" aria-label="Zoom out" disabled={zoom <= 1} onClick={() => setZoom(Math.max(1, zoom - 0.5))}><Icon name="minus" /></button>
          <button type="button" className="icon-btn" aria-label="Zoom in" disabled={zoom >= 3} onClick={() => setZoom(Math.min(3, zoom + 0.5))}><Icon name="plus" /></button>
          <button type="button" className="icon-btn phone-only" aria-label={tall ? "Make the source smaller" : "Make the source larger"}
            aria-pressed={tall} onClick={() => setTall(!tall)}><Icon name="expand" /></button>
        </div>
      </header>
      <div ref={paperRef} className="paper" tabIndex={0} role="region" aria-label="Source page picture, scrollable">
        <div style={{ position: "relative", overflow: "hidden", width: `${zoom * 100}%`,
          aspectRatio: size ? `${(x1 - x0) * size.w} / ${(y1 - y0) * size.h}` : undefined }}>
          <img ref={ref} src={image} onLoad={measure} alt={`Page ${item.page} of ${name}`}
            style={size ? { position: "absolute", maxWidth: "none", width: `${100 / (x1 - x0)}%`,
              left: `${(-x0 / (x1 - x0)) * 100}%`, top: `${(-y0 / (y1 - y0)) * 100}%` } : undefined} />
          {size && marks.map(({ key, box, tone, selected }) => (
            <i key={key} aria-hidden="true" data-tone={tone ?? undefined} className={`spot${selected ? " on" : ""}`} style={{
              left: `${((box[0] - x0) / (x1 - x0)) * 100}%`, top: `${((box[1] - y0) / (y1 - y0)) * 100}%`,
              width: `${((box[2] - box[0]) / (x1 - x0)) * 100}%`, height: `${((box[3] - box[1]) / (y1 - y0)) * 100}%` }} />
          ))}
        </div>
      </div>
      {marks.length > 0 && (
        <p className="legend">
          {marks.some((m) => m.tone === "fail") && <span><i className="spot" data-tone="fail" aria-hidden="true" /> Check fails here</span>}
          {marks.some((m) => m.tone === "fix") && <span><i className="spot" data-tone="fix" aria-hidden="true" /> Compare this number</span>}
          {marks.some((m) => m.tone === "used") && <span><i className="spot" data-tone="used" aria-hidden="true" /> Used by the selected total</span>}
          {chosen && <span><i className="spot on" aria-hidden="true" /> Selected</span>}
        </p>
      )}
    </section>
  );
}

/* ---------- the page ---------- */

const SHOWN = 3;

function Problems({ s, selected, onSelect }: { s: TableState; selected: string | null; onSelect: (key: string) => void }) {
  const [all, setAll] = useState(false);
  if (!s.problems.length) return null;
  // Failed checks are always shown. Only the hints can be folded.
  const fixed = s.problems.filter((p) => p.kind === "failed");
  const rest = s.problems.filter((p) => p.kind !== "failed");
  const list = [...fixed, ...(all ? rest : rest.slice(0, SHOWN))];
  return (
    <section className="problems" aria-label="Problems to look at">
      <ul>
        {list.map((p) => {
          const k = PROBLEM[p.kind];
          const body = <><Icon name={k.icon} className={k.tone} /><span><b className={k.tone}>{k.name}</b> {p.text}</span></>;
          return (
            <li key={p.id}>
              {p.key ? <button type="button" aria-pressed={p.key === selected} onClick={() => onSelect(p.key!)}>{body}<Icon name="next" /></button>
                : <div>{body}</div>}
            </li>
          );
        })}
      </ul>
      {rest.length > SHOWN && (
        <button type="button" className="text-btn" aria-expanded={all} onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show ${rest.length - SHOWN} more`}
        </button>
      )}
    </section>
  );
}

function Insights({ item, s }: { item: Item; s: TableState }) {
  const list = item.analytics.insights;
  if (!list.length) return null;
  const trust = (x: (typeof list)[number]) => {
    if (item.reviewed) return s.failed ? "Table signed off with failed checks" : "Table signed off";
    if (x.provisional) return "Provisional: this table or its numbers need checking first";
    if (!x.inputs.length) return "";
    return x.inputs.every((k) => s.cells.get(`${k.row}:${k.col}`)?.covered)
      ? "" : "Uses numbers that aren’t checked";
  };
  return (
    <details className="more">
      <summary>Insights <span>{list.length}</span></summary>
      <ul className="insights">
        {list.map((x, i) => (
          <li key={i}><p>{x.text}</p><p className="quiet"><span className="num">{x.formula}</span>{trust(x) && <> · {trust(x)}</>}</p></li>
        ))}
      </ul>
    </details>
  );
}

export function Bench({ doc, index, next, saving, stale, notice, error, onCorrect, onReviewed, onDownload, onRetry }: {
  doc: Doc; index: number; next: string | null; saving: boolean; stale: boolean; notice: string | null; error: string | null;
  onCorrect: (item: Item, key: string, value: string) => Promise<boolean>;
  onReviewed: (item: Item, reviewed: boolean) => void;
  onDownload: (index: number, format: "json" | "csv") => void; onRetry: () => void;
}) {
  const item = doc.items[index];
  const s = useMemo(() => tableState(item), [item]);
  const [selected, setSelected] = useState<string | null>(null);
  const [sourceOpen, setSourceOpen] = useState(true);
  const [confirming, setConfirming] = useState(false);
  const tableRef = useRef<HTMLTableElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  // `key` on Bench resets all of this when another table is opened.
  const cell = selected ? s.cells.get(selected) ?? nameState(item, selected) : undefined;
  const marks = useMemo(() => pageMarks(item, s, selected), [item, s, selected]);
  const focusCell = (key: string) =>
    requestAnimationFrame(() => {
      const el = tableRef.current?.querySelector<HTMLElement>(`[data-key="${key}"]`);
      el?.focus({ preventScroll: true });
      el?.scrollIntoView({ block: "nearest", inline: "nearest" });
    });
  // The evidence panel stays at the bottom of the window. Don't let it cover its own number.
  useEffect(() => {
    if (!selected) return;
    const frame = requestAnimationFrame(() => {
      const el = tableRef.current?.querySelector(`[data-key="${selected}"]`);
      const panel = document.querySelector(".evidence");
      if (!el || !panel) return;
      const hidden = el.getBoundingClientRect().bottom + 12 - panel.getBoundingClientRect().top;
      if (hidden > 0) window.scrollBy(0, hidden);
    });
    return () => cancelAnimationFrame(frame);
  }, [selected, item, notice, error]);
  function open(key: string) { setSelected(key); focusCell(key); }
  async function save(value: string) {
    if (!cell) return;
    const key = cell.key;
    if (await onCorrect(item, key, value)) focusCell(key);
  }
  function close() {
    if (selected) focusCell(selected);
    setSelected(null);
  }

  const facts = factsOf(item, s);
  const c = s.coverage;
  const shaded = [...s.cells.keys()].some((k) => isShaded(s, k));
  const failed = s.failed === 1 ? "1 failed check" : `${s.failed} failed checks`;

  return (
    <div className={`bench${sourceOpen ? "" : " wide"}`} onKeyDown={(e) => { if (e.key === "Escape" && selected && !confirming) close(); }}>
      <header className="bench-head">
        <div>
          <h1>{doc.name}</h1>
          {doc.pages_total > doc.pages_read && <p className="warn"><Icon name="alert" /> Only the first {doc.pages_read} of {doc.pages_total} pages were read.</p>}
        </div>
        <div className="actions">
          <a className="btn quiet" href={`#/ask/${doc.id}`}>Ask a question</a>
          {item.reviewed
            ? <><button className="btn quiet" disabled={saving || stale} onClick={() => onReviewed(item, false)}>Undo sign-off</button>
              {next && <a className="btn" href={next}>Next table to review</a>}</>
            : <button className="btn" disabled={saving || stale} onClick={() => setConfirming(true)}>Sign off</button>}
        </div>
      </header>

      {doc.items.length > 1 && (
        <nav className="tabs" aria-label="Tables in this document">
          {doc.items.map((it, i) => (
            <a key={it.id} href={`#/doc/${doc.id}/${i}`} aria-current={i === index ? "page" : undefined}>
              {it.validation.issues.length > 0 && <Icon name="alert" className="fail" label="Has failed checks" />}
              {tableName(it, i)} <span>page {it.page}</span>
            </a>
          ))}
        </nav>
      )}

      <section className="state" aria-label="Table status" aria-busy={saving}>
        {stale ? (
          <p className="fail" role="alert"><Icon name="alert" /> These results may be out of date.{" "}
            <button type="button" className="text-btn" onClick={onRetry}>Load the latest</button></p>
        ) : (
          <>
            <ul className={saving ? "updating" : ""}>
              {findings(facts).map((f) => (
                <li key={f.text} className={f.tone}>{f.tone !== "plain" && <Icon name={f.tone === "fail" ? "alert" : "eye"} />}{f.text}</li>
              ))}
              <li className={item.reviewed && s.failed ? "fail" : ""}>{item.reviewed && <Icon name="lock" />}{signOffText(facts)}</li>
            </ul>
            <p className={`cover${saving ? " updating" : ""}`}>
              {c && c.total > 0 && <span className="meter" aria-hidden="true"><i style={{ width: `${(c.covered / c.total) * 100}%` }} /></span>}
              {/* The line above already says when no checks could be run. */}
              {saving ? "Updating the results…" : coverageText({ ...s, checksRun: true })}
            </p>
            {s.checksRun && <p className="quiet">A misread number can still pass. Compare important ones with the source.</p>}
          </>
        )}
      </section>

      <Problems s={s} selected={selected} onSelect={open} />

      <div className="panes">
        {sourceOpen && <SourcePane item={item} image={doc.page_images[String(item.page)]} name={doc.name} marks={marks} />}
        <section className="data" aria-label="Table">
          <header>
            <h2>{tableName(item, index)}</h2>
            <div className="tools">
              <button type="button" className="text-btn" aria-pressed={!sourceOpen} onClick={() => setSourceOpen(!sourceOpen)}>
                {sourceOpen ? "Hide source" : "Show source"}
              </button>
            </div>
          </header>
          <DataTable item={item} s={s} selected={cell ? selected : null} tableRef={tableRef}
            onSelect={(key, again) => { setSelected(key); if (again) inputRef.current?.focus(); }} />
          <p className="key">
            {shaded && <><i className="swatch" aria-hidden="true" /> Shaded: not checked.</>}
          </p>
          <Evidence item={item} s={s} cell={cell} saving={saving || stale} notice={notice} error={error}
            onSelect={open} onSave={save} onClose={close} inputRef={inputRef} />
        </section>
      </div>

      <div className="extras">
        {item.corrections.length > 0 && (
          <section aria-label="Corrections" className="corrections">
            <h2>Corrections</h2>
            <ul>{item.corrections.map((x) => (
              <li key={x.key}>{x.where}<span className="num"><s>{x.from || "nothing"}</s> → <b>{x.to}</b></span></li>
            ))}</ul>
          </section>
        )}
        <Insights item={item} s={s} />
        <details className="more">
          <summary>What the marks mean</summary>
          <ul className="marks">
            <li><Icon name="alert" className="fail" /> A check fails at this number. Another number in the calculation may be the wrong one.</li>
            <li><Icon name="eye" className="warn" /> This number was hard to read.</li>
            <li><Icon name="spike" className="warn" /> Unusual, but possibly correct.</li>
            <li><Icon name="pencil" /> Corrected by a person.</li>
            <li><i className="swatch" aria-hidden="true" /> Not checked.</li>
            <li><Icon name="sum" /> Select a total to highlight the numbers it adds up.</li>
          </ul>
        </details>
        <details className="more">
          <summary>Downloads</summary>
          <ul className="files">
            <li><a className="text-btn" href={excelUrl(doc.id)}>Excel file</a>
              Every table in this document, with problems and corrections in colour.</li>
            <li><button type="button" className="text-btn" onClick={() => onDownload(index, "json")}>Full record (JSON)</button>
              Includes the checks, corrections and sign-off.</li>
            <li><button type="button" className="text-btn" onClick={() => onDownload(index, "csv")}>Table only (CSV)</button>
              Leaves out every warning, check and sign-off.</li>
            <li><a className="text-btn" href={fileUrl(doc.id)}>Original file</a> The file you added, unchanged.</li>
          </ul>
        </details>
      </div>

      {confirming && (
        <ConfirmDialog title="Sign off this table as it stands?"
          action={s.failed ? `Sign off with ${failed}` : "Sign off and lock"}
          onCancel={() => setConfirming(false)}
          onConfirm={() => { setConfirming(false); onReviewed(item, true); }}>
          <ul className="attest">
            <li>{coverageText(s)}</li>
            {s.failed > 0 && <li className="fail">{s.failed === 1 ? "1 check fails." : `${s.failed} checks fail.`}</li>}
            {facts.low_confidence > 0 && <li>{facts.low_confidence === 1 ? "1 number was" : `${facts.low_confidence} numbers were`} hard to read.</li>}
            {facts.corrections > 0 && <li>{facts.corrections === 1 ? "1 correction was" : `${facts.corrections} corrections were`} made.</li>}
          </ul>
          <p>Compare every value with the source{shaded ? ", including the shaded ones" : ""}. Check that no rows are missing and that the headings and units match too.</p>
          <p>Signing off locks the table until you undo it.</p>
        </ConfirmDialog>
      )}
    </div>
  );
}

"use client";

// Analytics: one document at a glance. Key figures over the years, what needs a look, and the
// facts worked out from its tables, with another document beside it if one is chosen.

import { useEffect, useState } from "react";
import { downloadDocument, getOverview } from "@/lib/api";
import type { DocSummary, Figure, FigurePoint, Overview } from "@/lib/types";
import { Icon, Skeleton } from "./components";

const linkTo = (p: { document_id: string; table_index: number }) => `#/doc/${p.document_id}/${p.table_index}`;
const doubtful = (p: FigurePoint) => p.status === "needs_review";

/** One figure over its years. Each has its own scale, so bars are only compared within a chart. */
function FigureChart({ f }: { f: Figure }) {
  const values = f.points.map((p) => p.number);
  const top = Math.max(0, ...values), bottom = Math.min(0, ...values), range = top - bottom || 1;
  const latest = f.points[f.points.length - 1];
  return (
    <li className="figure">
      <h3>{f.name}</h3>
      <p className="figure-now"><strong className="num">{latest.value}</strong> <span>{latest.year}{latest.unit && `, ${latest.unit}`}</span></p>
      <p className="figure-change">{f.change ? <><b className="num">{f.change.value}</b> from the year before{f.change.provisional && <span className="warn"> · needs review</span>}</> : "No year before it to compare with"}</p>
      <ul className="bars" aria-label={`${f.name} by year`}>
        {f.points.map((p) => (
          <li key={p.year}>
            <a href={linkTo(p)} aria-label={`${p.year}: ${p.value}${doubtful(p) ? ", needs review" : ""}. Open its table`}>
              <span className="plot" aria-hidden="true">
                <i className={`bar${p === latest ? " now" : ""}${p.number < 0 ? " below" : ""}`}
                  style={{ top: `${((top - Math.max(0, p.number)) / range) * 100}%`, height: `${(Math.abs(p.number) / range) * 100}%` }} />
                <i className="zero" style={{ top: `${(top / range) * 100}%` }} />
              </span>
              <span className="year num" aria-hidden="true">{doubtful(p) && <Icon name="alert" className="warn" />}{p.year}</span>
              <span className="tip num" aria-hidden="true">{p.value}{doubtful(p) && " · needs review"}</span>
            </a>
          </li>
        ))}
      </ul>
    </li>
  );
}

/** The same numbers as the charts, for reading or copying. */
function FigureTable({ figures }: { figures: Figure[] }) {
  const years = [...new Set(figures.flatMap((f) => f.points.map((p) => p.year)))].sort((a, b) => a - b);
  return (
    <details className="more">
      <summary>Show as a table</summary>
      <div className="scroll">
        <table className="grid plain">
          <thead><tr><th scope="col" className="l">Figure</th>{years.map((y) => <th key={y} scope="col" className="n">{y}</th>)}</tr></thead>
          <tbody>
            {figures.map((f) => (
              <tr key={f.id}><th scope="row" className="l">{f.name}</th>
                {years.map((y) => <td key={y} className="n">{f.points.find((p) => p.year === y)?.value ?? "–"}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

function Compared({ data, names }: { data: Overview; names: [string, string] }) {
  const rows = data.comparison;
  if (!rows) return null;
  return (
    <section className="block" aria-labelledby="compare-h">
      <h2 id="compare-h">Side by side</h2>
      {rows.length === 0 ? (
        <div className="nothing"><strong>Nothing to compare</strong>
          <p>These two documents don’t share a key figure, such as revenue, net profit or total assets. Choose another document to compare with.</p></div>
      ) : (
        <>
          <div className="scroll">
            <table className="grid plain">
              <thead><tr><th scope="col" className="l">Figure</th><th scope="col" className="n">{names[0]}</th><th scope="col" className="n">{names[1]}</th><th scope="col" className="n">Change</th></tr></thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.name}>
                    <th scope="row" className="l">{r.name}</th>
                    {r.facts.map((p, i) => (
                      <td key={i} className="n"><a href={linkTo(p)}>{p.value}</a> <span className="quiet">{p.year}</span>
                        {doubtful(p) && <Icon name="alert" className="warn" label="Needs review" />}</td>
                    ))}
                    <td className="n">{r.change?.value ?? "–"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="quiet">The latest year in each document. Check that both use the same currency and unit.</p>
        </>
      )}
    </section>
  );
}

const money = (v: number) => v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** What an invoice is made of, largest line first. */
function Invoices({ list, documentId }: { list: Overview["invoices"]; documentId: string }) {
  return list.map((v) => (
    <section key={v.table_index} className="block" aria-labelledby={`invoice-${v.table_index}`}>
      <h2 id={`invoice-${v.table_index}`}>{list.length > 1 ? `Invoice on page ${v.page}` : "What the invoice is for"}</h2>
      <div className="scroll">
        <table className="grid plain">
          <thead><tr><th scope="col" className="l">Line, largest first</th><th scope="col" className="n">Amount</th><th scope="col" className="n">Share of all lines</th></tr></thead>
          <tbody>
            {v.lines.map((x, i) => (
              <tr key={i}><th scope="row" className="l">{x.name || "No description"}</th><td className="n">{money(x.amount)}</td>
                <td className="n">{x.share === null ? "–" : <span className="share"><i className="meter" aria-hidden="true"><i style={{ width: `${x.share * 100}%` }} /></i>{(x.share * 100).toFixed(1)}%</span>}</td></tr>
            ))}
            {v.grand_total !== null && <tr className="total"><th scope="row" className="l">Grand total</th><td className="n">{money(v.grand_total)}</td><td /></tr>}
          </tbody>
        </table>
      </div>
      <p className="quiet">{v.provisional && "Not confirmed yet: this invoice still needs review. "}
        <a href={linkTo({ document_id: documentId, table_index: v.table_index })}>Open the invoice</a></p>
    </section>
  ));
}

export function AnalyticsPage({ docs, documentId, otherId }: { docs: DocSummary[]; documentId: string; otherId: string }) {
  const doc = docs.find((d) => d.id === documentId) ?? docs[0];
  const other = docs.find((d) => d.id === otherId && d.id !== doc?.id);
  const [data, setData] = useState<Overview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const failed = (e: unknown) => setError(e instanceof Error ? e.message : String(e));
  const id = doc?.id, otherKey = other?.id;
  useEffect(() => {
    if (!id) return;
    let outdated = false;                                       // ignore the answer if another was chosen
    setData(null); setError(null);
    getOverview(id, otherKey ?? null).then((o) => { if (!outdated) setData(o); })
      .catch((e) => { if (!outdated) failed(e); });
    return () => { outdated = true; };
  }, [id, otherKey]);

  if (!doc) {
    return <div className="empty"><h1>Analytics</h1><p>There are no saved documents yet.</p><a className="btn" href="#/">Add a document</a></div>;
  }
  const go = (a: string, b: string) => { window.location.hash = `#/analytics/${a}${b ? `/${b}` : ""}`; };
  const option = (d: DocSummary) => (
    <option key={d.id} value={d.id}>{d.name} ({new Date(d.created_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })})</option>
  );
  const open = data ? data.conflicts.length + data.warnings.length : 0;
  return (
    <div className="analytics">
      <div className="title row"><h1>Analytics</h1><button type="button" className="btn quiet" onClick={() => downloadDocument(doc, "excel").catch(failed)}>Download Excel</button></div>
      <div className="choose">
        <label><span>Document</span><select value={doc.id} onChange={(e) => go(e.target.value, e.target.value === otherKey ? "" : otherKey ?? "")}>{docs.map(option)}</select></label>
        {docs.length > 1 && (
          <label><span>Compare with</span><select value={otherKey ?? ""} onChange={(e) => go(doc.id, e.target.value)}>
            <option value="">Nothing</option>{docs.filter((d) => d.id !== doc.id).map(option)}</select></label>
        )}
      </div>
      {error && <p className="alert fail" role="alert"><Icon name="alert" /> {error}</p>}
      {!data && !error && <Skeleton rows={6} />}
      {data && (
        <>
          {open > 0 && (
            <section className="block" aria-labelledby="look-h">
              <h2 id="look-h">Worth a look <span>{open}</span></h2>
              <ul className="notices">
                {data.conflicts.map((c, i) => (
                  <li key={`c${i}`}><Icon name="alert" className="warn" />
                    <p>Two tables give a different <b>{c.name}</b> for {c.year}: {c.facts.map((p, j) => (
                      <span key={j}>{j > 0 && " and "}<a href={linkTo(p)}>{p.value} on page {p.page}</a></span>))}. They may cover different things, or one may be misread.</p></li>
                ))}
                {data.warnings.map((w, i) => (
                  <li key={`w${i}`}><Icon name={w.kind === "check" ? "alert" : "spike"} className={w.kind === "check" ? "fail" : "warn"} />
                    <p>{w.message} <a href={linkTo({ document_id: doc.id, table_index: w.table_index })}>Open table</a></p></li>
                ))}
              </ul>
            </section>
          )}
          <Compared data={data} names={[doc.name, other?.name ?? ""]} />
          <Invoices list={data.invoices} documentId={doc.id} />
          {data.comparison?.length !== 0 && (data.figures.length > 0 || data.invoices.length === 0) && <section className="block" aria-labelledby="figures-h">
            <h2 id="figures-h">Key figures</h2>
            {data.figures.length === 0 ? (
              <div className="nothing"><strong>No key figures found</strong>
                <p>Key figures are lines such as revenue, net profit and total assets, in a table with a column for each year.</p></div>
            ) : (
              <>
                <ul className="figures">{data.figures.map((f) => <FigureChart key={f.id} f={f} />)}</ul>
                <p className="quiet">Each chart has its own scale. Choose a bar to open its table.</p>
                <FigureTable figures={data.figures} />
              </>
            )}
          </section>}
          {data.insights.length > 0 && (
            <section className="block" aria-labelledby="facts-h">
              <h2 id="facts-h">Worked out from the tables <span>{data.insights.length}</span></h2>
              <ul className="facts">
                {data.insights.map((f, i) => (
                  <li key={i}><p>{f.text}</p>
                    <p className="quiet"><span className="num">{f.formula}</span> · <a href={linkTo({ document_id: doc.id, table_index: f.table_index })}>page {f.page}</a>
                      {f.provisional && " · not confirmed yet"}</p></li>
                ))}
              </ul>
            </section>
          )}
        </>
      )}
    </div>
  );
}

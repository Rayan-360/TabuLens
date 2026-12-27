"use client";

// Ask: a question on one side, and the place in the document its number came from on the other.

import { useEffect, useMemo, useRef, useState } from "react";
import { askQuestion, getDocument } from "@/lib/api";
import { pageMarks, tableState } from "@/lib/status";
import type { AskResult, Doc, DocSummary, Fact } from "@/lib/types";
import { SourcePane, gridOf, shown } from "./bench";
import { Icon, Skeleton, transition } from "./components";

// A signed-off number is a person's decision, not proof, so nothing here says "verified".
const TRUST: Record<Fact["status"], { text: string; tone: string; help: string }> = {
  reviewed: { text: "Signed off", tone: "", help: "" },
  checked: { text: "Adds up", tone: "", help: "" },
  needs_review: { text: "Needs review", tone: "warn", help: "Compare it with the source." },
  unchecked: { text: "Not checked", tone: "unchecked", help: "Compare it with the source." },
};

const TITLE: Record<AskResult["state"], string> = {
  answered: "Answer",
  possible: "Possible match, please check",
  not_found: "No clear answer",
  model_unavailable: "Can’t answer that right now",
};

const STATEMENT_STARTERS = ["Give me a summary", "How much did I spend in total?", "What was my biggest payment?", "What is my current balance?"];
const STARTERS = ["Give me a summary", "What was the growth from last year?", "What are the biggest expenses?", "Is the company profitable?"];

const idOf = (f: Fact) => `${f.table_id}:${f.key}`;
const same = (a: string, b: string) => a === b || Number(a.replace(/,/g, "")) === Number(b.replace(/,/g, ""));

/** One number found. Picking it shows where it came from. */
function FactButton({ f, big, on, onPick }: { f: Fact; big?: boolean; on: boolean; onPick: () => void }) {
  const t = TRUST[f.status];
  return (
    <li>
      <button type="button" className={`found-number${big ? " big" : ""}`} aria-pressed={on} onClick={onPick}>
        <strong className="num">{f.value}</strong>
        <span className="what">{f.label} · {f.column}</span>
        <span className="from">{f.section ? `${f.section} · ` : ""}{f.document} · page {f.page}</span>
        <span className={`trust ${t.tone}`}>{t.tone === "warn" && <Icon name="alert" />}<b>{t.text}</b>{t.help && <span>{t.help}</span>}</span>
      </button>
    </li>
  );
}

/** The number in its real row, with the rows around it, above the page it was read from. */
function Origin({ fact }: { fact: Fact }) {
  const [doc, setDoc] = useState<Doc | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let outdated = false;
    setDoc(null); setError(null);
    getDocument(fact.document_id).then((d) => { if (!outdated) setDoc(d); })
      .catch((e) => { if (!outdated) setError(e instanceof Error ? e.message : String(e)); });
    return () => { outdated = true; };
  }, [fact]);

  const item = doc?.items.find((it) => it.id === fact.table_id);
  const view = useMemo(() => {
    if (!item) return null;
    const s = tableState(item);
    const grid = gridOf(item, s);
    return { s, grid, at: grid.rows.findIndex((r) => r.keys.includes(fact.key)) };
  }, [item, fact.key]);
  // In a wide table, bring the number itself into view.
  const pick = useRef<HTMLTableCellElement>(null);
  useEffect(() => {
    const el = pick.current, box = el?.closest(".scroll");
    if (el && box) box.scrollLeft = el.offsetLeft + el.offsetWidth - box.clientWidth;
  }, [view]);
  const open = <a className="btn quiet" href={`#/doc/${fact.document_id}/${fact.table_index}`}>Open table</a>;

  if (error) return <div className="origin"><p className="alert fail" role="alert"><Icon name="alert" /> The source couldn’t be opened. {error}</p></div>;
  if (!doc) return <div className="origin"><Skeleton rows={6} /></div>;
  const cell = view?.s.cells.get(fact.key);
  // A list (a bank statement, an order) needs its whole row: the date alone doesn't say what a payment was.
  const [r, c] = fact.key.split(":").map(Number);
  const raw = item?.table.kind === "generic" ? item.table.cells : null;
  if (item && raw && fact.list && raw[r]?.[c] !== undefined && same(raw[r][c].trim(), fact.value)) {
    const from = item.validation.layout?.header_rows ?? 0;
    const side = (j: number) => (raw.slice(from).some((x) => /^[-(]?[\d.,]+\)?$/.test((x[j] ?? "").trim())) ? "n" : "l");
    return (
      <div className="origin">
        <section className="slice" aria-label="Where this number is in the table">
          <header><h2>In the table</h2>{open}</header>
          <div className="scroll">
            <table className="grid">
              <thead><tr>{(raw[from - 1] ?? []).map((h, i) => <th key={i} scope="col" className={side(i)}>{h}</th>)}</tr></thead>
              <tbody>
                {raw.slice(Math.max(from, r - 1), r + 2).map((cells, i) => {
                  const here = Math.max(from, r - 1) + i === r;
                  return (
                    <tr key={i} className={`detail${here ? " here" : ""}`}>
                      {cells.map((text, j) => (
                        <td key={j} ref={here && j === c ? pick : undefined} className={`${side(j)}${here && j === c ? " pick" : ""}`}>
                          <span className="v">{text || "–"}</span>{here && j === c && <span className="sr"> (the number found)</span>}
                        </td>
                      ))}
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
        <SourcePane key={item.id} item={item} image={doc.page_images[String(item.page)]} name={doc.name} marks={[]} />
      </div>
    );
  }
  if (!item || !view || view.at < 0 || !cell || !same(cell.value, fact.value)) {
    // The table was edited after the question was asked. Never show the old number beside the new row.
    return <div className="origin"><p className="alert warn"><Icon name="alert" /> This table has changed. Ask again to get the latest number.</p>{open}</div>;
  }
  const head = view.grid.head[view.grid.head.length - 1];
  return (
    <div className="origin">
      <section className="slice" aria-label="Where this number is in the table">
        <header><h2>In the table</h2>{open}</header>
        <div className="scroll">
          <table className="grid">
            {head && <thead><tr>{head.map((h, i) => <th key={i} scope="col" className={i ? "n" : "l"}>{h || (i ? "" : <span className="sr">Row</span>)}</th>)}</tr></thead>}
            <tbody>
              {view.grid.rows.slice(Math.max(0, view.at - 1), view.at + 2).map((row) => (
                <tr key={row.id} className={`${row.kind}${row.keys.includes(fact.key) ? " here" : ""}`}>
                  <th scope="row" className="l">{row.label || <span className="sr">Unlabelled row</span>}</th>
                  {row.keys.map((key, j) => (
                    <td key={j} ref={key === fact.key ? pick : undefined} className={`n${key === fact.key ? " pick" : ""}`}>
                      {key && <span className="v">{shown(item, key, view.s.cells.get(key)?.value ?? "") || "–"}</span>}
                      {key === fact.key && <span className="sr"> (the number found)</span>}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <SourcePane key={item.id} item={item} image={doc.page_images[String(item.page)]} name={doc.name}
        marks={pageMarks(item, view.s, fact.key).filter((m) => m.selected)} />
    </div>
  );
}

interface Suggestion { label: string; column: string; years: number }

/** Questions made from rows that are really in the saved tables, so each has something to find. */
function useSuggestions(docs: DocSummary[], documentId: string) {
  const [list, setList] = useState<Suggestion[]>([]);
  const [statement, setStatement] = useState(false);       // the newest document is a bank statement
  const ids = (documentId ? [documentId] : docs.slice(0, 5).map((d) => d.id)).join(",");
  useEffect(() => {
    let outdated = false;
    setList([]); setStatement(false);
    if (!ids) return;
    Promise.all(ids.split(",").map((id) => getDocument(id).catch(() => null))).then((found) => {
      if (outdated) return;
      setStatement(!!found[0]?.items.some((i) => i.table.kind === "generic" && /\bdate\b.*\bbalance\b/i.test((i.table.cells[0] ?? []).join(" "))));
      const perDoc = found.map((d) => (d?.items ?? []).flatMap((item) => {
        const layout = item.validation.layout;
        if (item.table.kind !== "generic" || !layout) return [];
        const { rows, head } = gridOf(item, tableState(item));
        const column = (head[head.length - 1]?.[1] ?? "").trim();
        if (!/\b(19|20)\d\d\b|FY\d\d/.test(column)) return [];
        const years = head[head.length - 1].filter((h) => /\b(19|20)\d\d\b|FY\d\d/.test(h)).length;
        return rows.filter((r) => r.kind !== "section" && r.keys[0] && r.label.trim())
          .map((r) => ({ label: r.label.replace(/[\s.:]+$/, ""), column, years }));
      }));
      // A name used by more than one row can't have one clear answer, so it isn't suggested.
      const uses = new Map<string, number>();
      for (const r of perDoc.flat()) uses.set(r.label.toLowerCase(), (uses.get(r.label.toLowerCase()) ?? 0) + 1);
      const out: Suggestion[] = [];
      // One from each document in turn, so a long table doesn't fill the list.
      for (let i = 0; out.length < 6 && i < 40; i++) {
        for (const rows of perDoc) {
          const s = rows[i];
          if (s && out.length < 6 && uses.get(s.label.toLowerCase()) === 1) out.push(s);
        }
      }
      setList(out);
    });
    return () => { outdated = true; };
  }, [ids]);
  return { suggestions: list, statement };
}

/** `documentId` limits the search to one document; "" searches all of them. */
export function AskPage({ docs, documentId }: { docs: DocSummary[]; documentId: string }) {
  const [question, setQuestion] = useState("");
  const [asked, setAsked] = useState<string | null>(null);
  const [data, setData] = useState<AskResult | null>(null);
  const [picked, setPicked] = useState<Fact | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [earlier, setEarlier] = useState<string[]>([]);
  const request = useRef(0);
  const previous = useRef("");          // the last question as understood, for "and in 2024?"
  const input = useRef<HTMLInputElement>(null);
  const known = docs.some((d) => d.id === documentId);
  const scope = known ? documentId : "";
  const { suggestions, statement } = useSuggestions(docs, scope);
  const busy = asked !== null && !data && !error;

  // Another document means the old answer no longer applies, even one still on its way.
  useEffect(() => {
    request.current++;
    previous.current = "";
    setAsked(null); setData(null); setPicked(null); setError(null);
  }, [scope]);

  async function ask(text: string, only?: string | null) {
    const q = text.trim();
    if (!q || busy) return;
    const mine = ++request.current;
    // A transition makes its change a moment later, so each one checks again that its question is
    // still the current one. All of them go through here, which keeps them in order.
    const show = (update: () => void) => transition(() => { if (mine === request.current) update(); });
    show(() => { setQuestion(q); setAsked(q); setData(null); setPicked(null); setError(null); });
    // Earlier questions are asked again when chosen, so an old answer is never shown as current.
    setEarlier((list) => [q, ...list.filter((x) => x !== q)].slice(0, 6));
    try {
      const found = await askQuestion(q, only || scope || null, previous.current);
      if (mine === request.current) previous.current = found.question;
      // A follow-up is kept in full, so it still makes sense when asked again on its own.
      setEarlier((list) => [...new Set(list.map((x) => (x === q ? found.question : x)))]);
      if (found.state === "model_unavailable") console.warn(found.message);       // the reason, for whoever runs the app
      show(() => { setData(found); setPicked(found.answers[0] ?? null); });
    } catch (err) {
      show(() => setError(err instanceof Error ? err.message : String(err)));
    }
  }
  function clear() {
    const mine = ++request.current;
    previous.current = "";
    transition(() => { if (mine !== request.current) return; setQuestion(""); setAsked(null); setData(null); setPicked(null); setError(null); });
    input.current?.focus();
  }

  if (!docs.length) {
    return <div className="empty"><h1>Ask</h1><p>There are no saved tables to ask about yet.</p><a className="btn" href="#/">Add a document</a></div>;
  }
  // Finding the right row says nothing about whether its number is right.
  const doubtful = data?.answers.some((f) => f.status === "needs_review");
  const warn = data?.state === "possible" || doubtful;
  const past = earlier.filter((q) => q !== asked && q !== data?.question);
  function choose(f: Fact) {
    setPicked(f);
    // On a narrow screen the source is below the list, so go to it.
    if (window.matchMedia("(max-width: 960px)").matches) {
      requestAnimationFrame(() => document.querySelector(".origin")?.scrollIntoView({ block: "start" }));
    }
  }
  // Two documents can have the same name, so say when each was added.
  const choiceName = (c: AskResult["choices"][number]) => {
    const doc = docs.find((d) => d.id === c.document_id);
    const twice = doc && c.label === doc.name && docs.filter((d) => d.name === doc.name).length > 1;
    return twice ? `${c.label} (${new Date(doc.created_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })})` : c.label;
  };
  const row = (f: Fact, big = false) => (
    <FactButton key={idOf(f)} f={f} big={big} on={!!picked && idOf(picked) === idOf(f)} onPick={() => choose(f)} />
  );

  return (
    <div className={`ask${asked === null ? " idle" : ""}`}>
      <div className="ask-top">
        {asked === null ? <h1>Find the number.<br />See where it came from.</h1> : <h1 className="sr">Ask</h1>}
        <form className="composer" onSubmit={(e) => { e.preventDefault(); ask(question); }}>
          <label className="sr" htmlFor="question">Question</label>
          <input id="question" ref={input} value={question} maxLength={500} placeholder="What were net sales in 2025?"
            autoComplete="off" onChange={(e) => setQuestion(e.target.value)} />
          <div className="composer-foot">
            <label className="scope"><span>Search</span>
              <select value={scope} onChange={(e) => { window.location.hash = e.target.value ? `#/ask/${e.target.value}` : "#/ask"; }}>
                <option value="">All documents</option>
                {docs.map((d) => (
                  <option key={d.id} value={d.id}>{d.name} ({new Date(d.created_at).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })})</option>
                ))}
              </select>
            </label>
            {asked !== null && <button type="button" className="text-btn quiet" onClick={clear}>New question</button>}
            <button className="btn" disabled={busy || !question.trim()}>{busy ? "Looking…" : "Ask"}</button>
          </div>
        </form>
      </div>

      {asked === null && (
        <section className="starters" aria-label="Questions to start with">
          {(statement ? STATEMENT_STARTERS : STARTERS).map((q) => <button key={q} type="button" onClick={() => ask(q)}>{q}</button>)}
        </section>
      )}

      {asked === null && suggestions.length > 0 && (
        <section className="suggest" aria-labelledby="suggest-h">
          <h2 id="suggest-h">In your tables</h2>
          <ul>
            {suggestions.map((s, i) => {
              const change = i % 2 === 1 && s.years > 1;       // some to look up, some to work out
              return (
                <li key={s.label}>
                  <button type="button" onClick={() => ask(change ? `How much did ${s.label} change?` : `What was ${s.label} in ${s.column}?`)}>
                    <span>{s.label}</span><span className="num">{change ? "change" : s.column}</span><Icon name="next" />
                  </button>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      <div aria-live="polite" aria-busy={busy}>
        {busy && <div className="looking"><span className="sr">Looking through your tables</span><i /><i /><i /><i /><i /></div>}
        {error && <p className="alert fail" role="alert"><Icon name="alert" /> {error}</p>}
        {data && (
          <div className={`sheet ${data.state}${picked ? "" : " alone"}`}>
            <section className="finding">
              <p className="asked">{asked}</p>
              {data.question !== asked && <p className="quiet">Understood as: {data.question}</p>}
              <h2 className={warn ? "warn" : ""}>{warn && <Icon name="alert" />}{data.choices.length ? "Which one do you mean?" : TITLE[data.state]}</h2>
              {data.state === "model_unavailable" ? <p>Try the exact name of a row, such as “Net profit in 2025”.</p>
                : data.message && <p className={data.brief ? "quiet" : ""}>{data.message}</p>}
              {data.choices.length > 0 && (
                <div className="starters choices" role="group" aria-label="Choose what you mean">
                  {data.choices.map((c, i) => <button key={i} type="button" onClick={() => ask(c.question, c.document_id)}>{choiceName(c)}</button>)}
                </div>
              )}
              {doubtful && <p className="warn">Some of these numbers need review. Compare them with the source.</p>}
              {data.calculation && (
                <div className="worked">
                  <strong className="num">{data.calculation.value}</strong>
                  <p>{data.calculation.text}</p>
                  {data.calculation.formula && <p className="working">Working: <span className="num">{data.calculation.formula}</span></p>}
                  {data.calculation.note && <p className="quiet">{data.calculation.note}</p>}
                </div>
              )}
              {data.brief && (
                <div className="brief">
                  {data.brief.title && <h3>{data.brief.title}</h3>}
                  <ul>
                    {data.brief.lines.map((line, i) => {
                      const from = line.facts[line.facts.length - 1];
                      return (
                        <li key={i}>
                          <button type="button" aria-pressed={!!picked && line.facts.some((f) => idOf(f) === idOf(picked))} onClick={() => choose(from)}>
                            <strong className="num">{line.value}</strong>
                            <span>{line.text}</span>
                            {line.note && <small>{line.note}</small>}
                            {line.provisional && !data.brief!.lines.every((x) => x.provisional) && <small className="warn"><Icon name="alert" /> Needs review</small>}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                  {data.brief.note && <p className="quiet">{data.brief.note}</p>}
                  <details className="more">
                    <summary>Numbers used <span>{data.answers.length}</span></summary>
                    <ul className="numbers">{data.answers.map((f) => row(f))}</ul>
                  </details>
                </div>
              )}
              {!data.brief && data.answers.length > 0 && (
                <>
                  {data.calculation && <h3>Numbers used</h3>}
                  {/* Only a single answer is set large. With several, none is presented as the one. */}
                  <ul className="numbers">{data.answers.map((f) => row(f, data.answers.length === 1))}</ul>
                </>
              )}
              {data.related.length > 0 && (
                <details className="more" open={!data.answers.length && !data.choices.length}>
                  <summary>{data.answers.length ? "Other numbers found" : "Closest rows"} <span>{data.related.length}</span></summary>
                  <ul className="numbers">{data.related.map((f) => row(f))}</ul>
                </details>
              )}
            </section>
            {picked && <Origin key={idOf(picked)} fact={picked} />}
          </div>
        )}
      </div>

      {asked !== null && past.length > 0 && (
        <section className="earlier" aria-labelledby="earlier-h">
          <h2 id="earlier-h">Ask again</h2>
          {past.map((q) => <button key={q} type="button" disabled={busy} onClick={() => ask(q)}>{q}</button>)}
        </section>
      )}
    </div>
  );
}

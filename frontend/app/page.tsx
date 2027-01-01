"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ApiError, correctCell, deleteDocument, download, downloadDocument, getDocument, listDocuments, setReviewed, submitDocument,
} from "@/lib/api";
import { auth } from "@/lib/auth";
import { changeText, coverageText, nameState, signOffText, tableState } from "@/lib/status";
import type { Doc, DocSummary, Item, Table } from "@/lib/types";
import { AnalyticsPage } from "./analytics";
import { AskPage } from "./ask";
import { Bench } from "./bench";
import {
  Documents, FILTERS, Icon, Mark, ProofDemo, Samples, Skeleton, TableLink, ThemeSwitch, Upload, transition,
  type DownloadFormat, type FilterId, type IconName,
} from "./components";
import { AccountMenu, NewPassword, SignIn, type Account } from "./sign-in";

/* The address decides what is shown, so refresh, Back and links all work:
   #/  ·  #/documents/<filter>  ·  #/ask  ·  #/ask/<id>  ·  #/analytics/<id>/<other id>  ·  #/doc/<id>  ·  #/doc/<id>/<table index>
   Older links still work: #/review and #/history open Documents. */
type Route =
  | { view: "home" }
  | { view: "documents"; filter: FilterId }
  | { view: "ask"; documentId: string }
  | { view: "analytics"; documentId: string; otherId: string }
  | { view: "doc"; id: string; index: number | null };

function parseRoute(hash: string): Route {
  const [, view, id, index] = hash.replace(/^#/, "").split("/");
  if (view === "documents") return { view, filter: FILTERS.find((f) => f.id === id)?.id ?? "open" };
  if (view === "review") return { view: "documents", filter: "open" };
  if (view === "history") return { view: "documents", filter: "all" };
  if (view === "ask") return { view, documentId: id ?? "" };
  if (view === "analytics") return { view, documentId: id ?? "", otherId: index ?? "" };
  if (view === "doc" && id) return { view, id, index: /^\d+$/.test(index ?? "") ? Number(index) : null };
  return { view: "home" };
}

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** The table named in the address, else the first one still needing a person, else the first. */
function pickTable(doc: Doc, index: number | null): number {
  if (index !== null && index < doc.items.length) return index;
  return Math.max(0, doc.items.findIndex((it) => !it.reviewed && it.review.state === "needs_review"));
}

function csvOf(table: Table): string {
  const esc = (v: unknown) => {
    let s = v == null ? "" : String(v);
    if (/^[=+@\t\r]/.test(s)) s = `'${s}`;          // text from a document must not run as a spreadsheet formula
    return /[",\r\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  if (table.kind === "generic") return table.cells.map((r) => r.map(esc).join(",")).join("\n");
  const rows: unknown[][] = [["Description", "Qty", "Unit price", "Line total"],
    ...table.line_items.map((l) => [l.description, l.qty, l.unit_price, l.line_total]),
    ["Subtotal", "", "", table.subtotal], ["Tax", "", "", table.tax],
    ...(table.extras || []).map((x) => [x.label, "", "", x.amount]), ["Grand total", "", "", table.grand_total]];
  return rows.map((r) => r.map(esc).join(",")).join("\n");
}

/** The app, or the sign-in page first when sign-in is on. */
export default function App() {
  const [account, setAccount] = useState<Account | null | undefined>(undefined);     // undefined until the browser is asked
  const [resetting, setResetting] = useState(false);                                 // opened from a reset email
  useEffect(() => {
    if (!auth) return;
    const { data } = auth.onAuthStateChange((event, session) => {
      if (event === "PASSWORD_RECOVERY") setResetting(true);
      setAccount(session && { id: session.user.id, email: session.user.email || null, name: session.user.user_metadata.full_name || null });
    });
    return () => data.subscription.unsubscribe();
  }, []);
  if (!auth) return <Home account={null} />;
  if (account === undefined) return null;
  if (account && resetting) return <NewPassword onDone={() => setResetting(false)} />;
  return account ? <Home key={account.id} account={account} /> : <SignIn />;         // the key: nothing stays from the last person
}

function Home({ account }: { account: Account | null }) {
  const [route, setRoute] = useState<Route | null>(null);      // null until the address is read
  const [reading, setReading] = useState<string | null>(null); // the name of the file being read
  const [uploadError, setUploadError] = useState<string | null>(null);

  const [doc, setDoc] = useState<Doc | null>(null);
  const [docError, setDocError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [stale, setStale] = useState(false);                   // the server may hold something newer
  const [changeError, setChangeError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);   // what the last correction changed

  const [docs, setDocs] = useState<DocSummary[] | null>(null);
  const [listError, setListError] = useState<string | null>(null);

  useEffect(() => {
    const read = () => { setRoute(parseRoute(window.location.hash)); setChangeError(null); setNotice(null); };
    const move = () => { transition(read); };
    read();
    window.addEventListener("hashchange", move);
    return () => window.removeEventListener("hashchange", move);
  }, []);

  // Only the newest list request may update the page.
  const listRequest = useRef(0);
  const refreshList = useCallback(async () => {
    const mine = ++listRequest.current;
    try {
      const list = await listDocuments();
      if (mine === listRequest.current) { setDocs(list); setListError(null); }
    } catch (e) {
      if (mine === listRequest.current) setListError(message(e));
    }
  }, []);

  const view = route?.view;
  const docId = route?.view === "doc" ? route.id : null;

  // Refreshes the review count too, which is shown on every page.
  useEffect(() => { if (view) refreshList(); }, [view, docId, refreshList]);

  useEffect(() => {
    if (!docId) return;
    let outdated = false;                                       // ignore the answer if the address changed
    setDocError(null);
    setStale(false);
    setDoc((d) => (d?.id === docId ? d : null));
    getDocument(docId).then((d) => { if (!outdated) setDoc(d); })
      .catch((e) => { if (!outdated) { setDoc(null); setDocError(message(e)); } });
    return () => { outdated = true; };
  }, [docId]);

  // Pin the table that was opened. Otherwise correcting or signing off a table would
  // re-run the "first one needing review" choice and jump to a different table.
  useEffect(() => {
    if (route?.view !== "doc" || route.index !== null || doc?.id !== route.id) return;
    const index = pickTable(doc, null);
    window.history.replaceState(null, "", `#/doc/${route.id}/${index}`);
    setRoute({ ...route, index });
  }, [route, doc]);

  const docName = docId && doc?.id === docId ? doc.name : null;
  useEffect(() => {
    const page = docName ?? { home: "Add a document", documents: "Documents", ask: "Ask", analytics: "Analytics", doc: "Document" }[view ?? "home"];
    document.title = `${page} · TabuLens`;
  }, [view, docName]);

  async function handleFile(file: File) {
    if (reading) return;
    setReading(file.name); setUploadError(null);
    try {
      const saved = await submitDocument(file);
      if (parseRoute(window.location.hash).view === "home") {
        setDoc(saved);
        window.location.hash = `#/doc/${saved.id}`;
      } else {
        refreshList();                                          // they moved on: it is in Documents
      }
    } catch (e) {
      setUploadError(message(e));
    } finally { setReading(null); }
  }

  /** Save one change to one table, then show exactly what the server stored. */
  async function change(documentId: string, action: () => Promise<Item>, describe?: (next: Item) => string): Promise<boolean> {
    setChangeError(null); setNotice(null); setSaving(true);
    try {
      const next = await action();
      setDoc((d) => (d?.id === documentId ? { ...d, items: d.items.map((it) => (it.id === next.id ? next : it)) } : d));
      setNotice(describe ? describe(next) : null);
      return true;
    } catch (e) {
      setChangeError(message(e));
      // After a conflict or a lost connection, what is on screen may no longer be what is saved.
      if (!(e instanceof ApiError) || e.status === 0 || e.status === 409 || e.status >= 500) await reload(documentId);
      return false;
    } finally {
      setSaving(false);
      refreshList();
    }
  }

  async function reload(documentId: string) {
    try {
      const latest = await getDocument(documentId);
      setDoc((d) => (d?.id === documentId ? latest : d));
      setStale(false);
    } catch { setStale(true); }
  }

  const correct = (documentId: string) => (item: Item, key: string, value: string) =>
    change(documentId, () => correctCell(item, key, value), (next) => nameState(item, key)
      ? `Saved. ${changeText(tableState(item), tableState(next))}`
      : `Saved. ${changeText(tableState(item), tableState(next))} Passing doesn’t prove the new value matches the source.`);

  async function onDelete(id: string) {
    try {
      await deleteDocument(id);
      setDoc((d) => (d?.id === id ? null : d));
      await refreshList();
    } catch (e) {
      await refreshList();
      setListError(message(e));
    }
  }

  async function onDownload(d: Doc, index: number, format: DownloadFormat) {
    if (format === "file" || format === "excel") {
      setChangeError(null);
      return downloadDocument(d, format).catch((e) => setChangeError(message(e)));
    }
    const it = d.items[index];
    const s = tableState(it);
    const base = `${d.name.replace(/\.[^.]+$/, "")}-page${it.page}-table${index + 1}${it.corrections.length ? "-corrected" : ""}`;
    if (format === "csv") return download(`${base}.csv`, `\uFEFF${csvOf(it.table)}`, "text/csv");     // the mark makes Excel read €, ₹ and accents
    download(`${base}.json`, JSON.stringify({
      document: d.name, checked_at: d.created_at, page: it.page,
      status: { sign_off: signOffText({ reviewed: it.reviewed, failed: s.failed }), coverage: coverageText(s) },
      review: { state: it.reviewed ? "reviewed" : it.review.state, reviewed_at: it.reviewed_at,
        reasons: it.review.reasons, low_confidence: it.review.low_confidence, corrections: it.corrections },
      checks: { status: it.validation.status, issues: it.validation.issues.map((x) => x.message), all: it.validation.checks ?? null },
      analytics: it.analytics,
      table: it.table,
    }, null, 2), "application/json");
  }

  const waiting = (docs || []).flatMap((d) => d.summaries.filter((t) => t.waiting).map((t) => ({ d, t })));
  waiting.sort((a, b) => Number(b.t.failed > 0) - Number(a.t.failed > 0));      // failed checks first
  const links: { to: string; name: string; icon: IconName; on: boolean; count?: number }[] = [
    { to: "#/", name: "Add document", icon: "plus", on: view === "home" },
    { to: "#/documents/open", name: "Documents", icon: "list", on: view === "documents" || view === "doc", count: waiting.length },
    { to: docId ? `#/analytics/${docId}` : "#/analytics", name: "Analytics", icon: "chart", on: view === "analytics" },
    { to: "#/ask", name: "Ask", icon: "ask", on: view === "ask" },
  ];

  const listProblem = listError && (
    <p className="alert fail" role="alert"><Icon name="alert" /> {listError}{" "}
      <button type="button" className="text-btn" onClick={refreshList}>Try again</button></p>
  );

  function renderHome() {
    return (
      <div className="home ruled"><div className="page">
        <div className="intake">
          <div className="hero">
            <h1>See which numbers add up.</h1>
            <p className="lede">Add a financial document. TabuLens reads its tables, checks the totals it can, and shows what still needs your attention.</p>
            <Upload onFile={handleFile} reading={reading} />
            {uploadError && <p className="alert fail" role="alert"><Icon name="alert" /> Not added. {uploadError}</p>}
            <p className="privacy"><Icon name="lock" /> Saved on this computer but <b>not encrypted</b>. Don’t add confidential files.</p>
          </div>
          <ProofDemo onFile={handleFile} disabled={reading !== null} onError={setUploadError} />
        </div>
        {waiting.length > 0 && (
          <section className="next-up" aria-labelledby="next-h">
            <header><h2 id="next-h">Needs your attention</h2><a className="text-btn" href="#/documents/open">View all</a></header>
            {waiting.slice(0, 3).map(({ d, t }) => <TableLink key={`${d.id}:${t.index}`} doc={d} t={t} name={d.name} />)}
          </section>
        )}
        <Samples onFile={handleFile} disabled={reading !== null} onError={setUploadError} />
        {listProblem}
      </div></div>
    );
  }

  function renderDoc(id: string, index: number | null) {
    if (doc?.id !== id) {
      return (
        <div className="page">
          {docError ? (
            <div className="title"><h1>Can’t open this document</h1><p>{docError}</p>
              <p><a className="btn quiet" href="#/documents/all">Go to Documents</a></p></div>
          ) : <><h1 className="sr">Opening document</h1><Skeleton rows={8} /></>}
        </div>
      );
    }
    const selected = pickTable(doc, index);
    const others = waiting.filter(({ d, t }) => d.id !== id || t.index !== selected);
    const next = others.find(({ d }) => d.id === id) ?? others[0];        // this document first
    return (
      <div className="page full">
        <Bench key={doc.items[selected].id} doc={doc} index={selected} next={next ? `#/doc/${next.d.id}/${next.t.index}` : null} saving={saving} stale={stale} notice={notice} error={changeError}
          onCorrect={correct(id)}
          onReviewed={(item, reviewed) => { change(id, () => setReviewed(item, reviewed)); }}
          onDownload={(i, format) => onDownload(doc, i, format)}
          onRetry={() => { setChangeError(null); reload(id); }} />
      </div>
    );
  }

  return (
    <>
      <a className="skip" href="#main" onClick={(e) => { e.preventDefault(); document.getElementById("main")?.focus(); }}>Skip to content</a>
      <header className="topbar">
        <a className="brand" href="#/" aria-label="TabuLens home"><Mark />TabuLens</a>
        <nav className="nav" aria-label="Main">
          {links.map((l) => (
            <a key={l.to} href={l.to} aria-current={l.on ? "page" : undefined}>
              {l.on && <i className="nav-marker" aria-hidden="true" />}
              <Icon name={l.icon} /><span>{l.name}</span>
              {!!l.count && <span className="count" title={`${l.count} to review`}>{l.count}<span className="sr"> to review</span></span>}
            </a>
          ))}
        </nav>
        {reading && view !== "home" && <span className="busy" role="status">Reading {reading}…</span>}
        {account ? <AccountMenu account={account} /> : <ThemeSwitch />}
      </header>

      <main id="main" tabIndex={-1}>
        {route?.view === "home" && renderHome()}
        {route?.view === "documents" && (
          <div className="page">
            <div className="title"><h1>Documents</h1></div>
            {listProblem}
            {docs ? <Documents docs={docs} filter={route.filter} onDelete={onDelete} /> : !listError && <Skeleton rows={6} />}
          </div>
        )}
        {route?.view === "analytics" && (
          <div className="page">
            {listProblem}
            {docs ? <AnalyticsPage docs={docs} documentId={route.documentId} otherId={route.otherId} />
              : !listError && <><h1 className="sr">Analytics</h1><Skeleton rows={6} /></>}
          </div>
        )}
        {route?.view === "ask" && (
          <div className="ruled"><div className="page">
            {listProblem}
            {docs ? <AskPage docs={docs} documentId={route.documentId} /> : !listError && <><h1 className="sr">Ask</h1><Skeleton rows={3} /></>}
          </div></div>
        )}
        {route?.view === "doc" && renderDoc(route.id, route.index)}
      </main>
    </>
  );
}

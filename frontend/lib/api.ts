// Single seam between UI and backend. If the backend later goes async (job
// submit + poll), only this file changes.

import { signedInHeader } from "./auth";
import type { AskResult, Doc, DocSummary, Item, Overview } from "./types";

const BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  const who = await signedInHeader();
  let res: Response;
  try {
    res = await fetch(`${BASE}${path}`, { cache: "no-store", ...init, headers: { ...init?.headers, ...who } });
  } catch {
    throw new ApiError("Can’t connect to TabuLens.", 0);
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new ApiError(typeof body.detail === "string" ? body.detail : `Request failed (${res.status})`, res.status);
  }
  return res;
}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await request(path, init);
  return res.status === 204 ? (undefined as T) : res.json();
}

const json = (method: string, body: unknown): RequestInit =>
  ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

/** Upload, read, check and save a document. */
export function submitDocument(file: File): Promise<Doc> {
  const form = new FormData();
  form.append("file", file);
  return call("/extract", { method: "POST", body: form });
}

export const listDocuments = () => call<DocSummary[]>("/documents");
export const getDocument = (id: string) => call<Doc>(`/documents/${encodeURIComponent(id)}`);
export const deleteDocument = (id: string) => call<void>(`/documents/${encodeURIComponent(id)}`, { method: "DELETE" });

/** Save something as a file on the visitor's computer. */
export function download(name: string, content: BlobPart, type: string) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  Object.assign(document.createElement("a"), { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);          // some browsers still need it just after the click
}

/** The original file, or every table as Excel. Fetched, because a plain link cannot say who is asking. */
export async function downloadDocument(doc: { id: string; name: string }, what: "file" | "excel") {
  const res = await request(`/documents/${encodeURIComponent(doc.id)}/${what}`);
  const name = what === "file" ? doc.name : `${doc.name.replace(/\.[^.]+$/, "")}.xlsx`;
  download(name, await res.blob(), "application/octet-stream");
}

/** Key figures, facts and warnings for a whole document, with another beside it if given. */
export const getOverview = (id: string, compareWith: string | null) =>
  call<Overview>(`/documents/${encodeURIComponent(id)}/overview${compareWith ? `?compare_with=${encodeURIComponent(compareWith)}` : ""}`);

/** Find saved numbers that answer a question, in one document or (null) all of them. */
export const askQuestion = (question: string, documentId: string | null, previous = "") =>
  call<AskResult>("/ask", json("POST", { question, document_id: documentId, previous }));

/** Correct one cell of the saved table; returns it re-checked. 409 = changed elsewhere. */
export const correctCell = (item: Item, key: string, value: string) =>
  call<Item>(`/tables/${item.id}/corrections`, json("POST", { version: item.version, key, value }));

export const setReviewed = (item: Item, reviewed: boolean) =>
  call<Item>(`/tables/${item.id}/reviewed`, json("PUT", { version: item.version, reviewed }));

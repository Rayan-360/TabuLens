"""Saved documents, tables and corrections (SQLite).

The ONLY module that talks to the database, so moving to Postgres later means
replacing this file. One local file, no server: backend/data/tabulens.db, or
TABULENS_DB. It is NOT encrypted and is kept out of git.

  documents    the uploaded file, its page previews, details and its owner
  tables       `original` (as extracted, never changed), `current` (with corrections),
               and the assessment (checks, review status, analytics, suggestions) of `current`
  corrections  append-only log of every edit, including ones later undone

`version` goes up on every change. A change made against an older version is refused
(Conflict), so two open tabs cannot silently overwrite each other, and a sign-off
always refers to the numbers the reviewer actually saw.

Every public function takes the `owner` first and only ever sees that person's documents;
someone else's document is simply NotFound.

Run standalone to self-check:  python -m app.core.store
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

DEFAULT_DB = Path(__file__).resolve().parents[2] / "data" / "tabulens.db"
SCHEMA_VERSION = 2
SCHEMA = """
CREATE TABLE documents (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, file BLOB NOT NULL,
  pages_total INTEGER NOT NULL, pages_read INTEGER NOT NULL,
  page_images TEXT NOT NULL, created_at TEXT NOT NULL, owner TEXT NOT NULL);
CREATE INDEX documents_owner ON documents(owner);
CREATE TABLE tables (
  id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  position INTEGER NOT NULL, page INTEGER NOT NULL,
  original TEXT NOT NULL, current TEXT NOT NULL, assessment TEXT NOT NULL,
  reviewed_at TEXT, version INTEGER NOT NULL DEFAULT 1);
CREATE INDEX tables_document ON tables(document_id);
CREATE TABLE corrections (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  table_id TEXT NOT NULL REFERENCES tables(id) ON DELETE CASCADE,
  key TEXT NOT NULL, place TEXT NOT NULL, old TEXT NOT NULL, new TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX corrections_table ON corrections(table_id);
"""


# Version 1 had no owners: what is saved there belongs to the person at this computer.
LOCAL = "local"
UPGRADE = f"""
ALTER TABLE documents ADD COLUMN owner TEXT NOT NULL DEFAULT '{LOCAL}';
CREATE INDEX documents_owner ON documents(owner);
"""


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _db(write: bool = False):
    """A connection per call (safe across threads). Commits on success, else rolls back."""
    path = Path(os.environ.get("TABULENS_DB") or DEFAULT_DB)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10, isolation_level=None)
    try:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA secure_delete = ON")       # overwrite deleted documents in the file
        if con.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            _create(con)
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield con
        con.execute("COMMIT")
    finally:
        con.close()                                    # an open transaction is rolled back


def _create(con: sqlite3.Connection) -> None:
    con.execute("BEGIN IMMEDIATE")                     # only one thread creates or upgrades it
    found = con.execute("PRAGMA user_version").fetchone()[0]
    if found in (0, 1):
        for statement in (UPGRADE if found else SCHEMA).split(";"):
            if statement.strip():
                con.execute(statement)
        con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    elif found != SCHEMA_VERSION:
        raise RuntimeError(f"The database has version {found}, but this code needs {SCHEMA_VERSION}.")
    con.execute("COMMIT")


# ---------------------------------------------------------------- reading

def _net_corrections(con: sqlite3.Connection, table_id: str) -> list[dict]:
    """What differs from the original now: first old value -> latest new value, per cell."""
    net: dict[str, dict] = {}
    for c in con.execute("SELECT * FROM corrections WHERE table_id = ? ORDER BY id", (table_id,)):
        if c["key"] in net:
            net[c["key"]]["to"] = c["new"]
        else:
            net[c["key"]] = {"key": c["key"], "where": c["place"], "from": c["old"], "to": c["new"]}
    return [n for n in net.values() if n["from"] != n["to"]]


def _item(con: sqlite3.Connection, row: sqlite3.Row) -> dict:
    return {"id": row["id"], "page": row["page"], "version": row["version"],
            "table": json.loads(row["current"]), **json.loads(row["assessment"]),
            "reviewed": row["reviewed_at"] is not None, "reviewed_at": row["reviewed_at"],
            "corrections": _net_corrections(con, row["id"])}


def _waiting(item: dict) -> bool:
    """Still needs a person: not signed off, and unverified, unusual or corrected."""
    return not item["reviewed"] and bool(
        item["review"]["state"] != "verified" or item["analytics"]["anomalies"] or item["corrections"])


def _summary(index: int, item: dict) -> dict:
    """What a list needs to describe one table. The website puts it into words (lib/status.ts)."""
    table, validation = item["table"], item["validation"]
    return {"index": index, "page": item["page"], "reviewed": item["reviewed"], "checks_run": bool(validation.get("checks")),
            "failed": len(validation.get("issues", [])),
            "low_confidence": len(item["review"].get("low_confidence", [])),
            "unusual": len(item["analytics"]["anomalies"]), "corrections": len(item["corrections"]),
            "waiting": _waiting(item)}


def _items(con: sqlite3.Connection, document_id: str) -> list[dict]:
    rows = con.execute("SELECT * FROM tables WHERE document_id = ? ORDER BY position", (document_id,))
    return [_item(con, r) for r in rows.fetchall()]


def get_document(owner: str, document_id: str) -> dict:
    with _db() as con:
        d = con.execute("SELECT id, name, pages_total, pages_read, page_images, created_at "
                        "FROM documents WHERE id = ? AND owner = ?", (document_id, owner)).fetchone()
        if d is None:
            raise NotFound("That document no longer exists.")
        return {**dict(d), "page_images": json.loads(d["page_images"]), "items": _items(con, document_id)}


def list_documents(owner: str) -> list[dict]:
    """Newest first. Every table still waiting for a person is listed under its document."""
    with _db() as con:
        out = []
        for d in con.execute("SELECT id, name, pages_total, created_at FROM documents WHERE owner = ? "
                             "ORDER BY created_at DESC, rowid DESC", (owner,)).fetchall():
            items = _items(con, d["id"])
            waiting = [{"index": i, "page": it["page"], "state": it["review"]["state"],
                        "reasons": it["review"]["reasons"], "unusual": len(it["analytics"]["anomalies"]),
                        "corrections": len(it["corrections"])}
                       for i, it in enumerate(items) if _waiting(it)]
            out.append({**dict(d), "tables": len(items), "waiting": waiting,
                        "summaries": [_summary(i, it) for i, it in enumerate(items)]})
        return out


def all_tables(owner: str, document_id: str | None = None) -> list[dict]:
    """Every table this owner saved (or one document's), newest document first, for search."""
    with _db() as con:
        where, args = ("AND id = ?", (owner, document_id)) if document_id else ("", (owner,))
        docs = con.execute(f"SELECT id, name FROM documents WHERE owner = ? {where} ORDER BY created_at DESC, rowid DESC", args).fetchall()
        if document_id and not docs:
            raise NotFound("That document no longer exists.")
        return [{"document_id": d["id"], "document": d["name"], "index": i, "item": item}
                for d in docs for i, item in enumerate(_items(con, d["id"]))]


def get_file(owner: str, document_id: str) -> tuple[str, bytes]:
    with _db() as con:
        d = con.execute("SELECT name, file FROM documents WHERE id = ? AND owner = ?", (document_id, owner)).fetchone()
        if d is None:
            raise NotFound("That document no longer exists.")
        return d["name"], d["file"]


# ---------------------------------------------------------------- writing

def save_document(owner: str, name: str, data: bytes, doc: dict) -> str:
    """Save a fresh extraction (all or nothing) and return its id."""
    document_id = uuid.uuid4().hex
    with _db(write=True) as con:
        con.execute("INSERT INTO documents (id, name, file, pages_total, pages_read, page_images, created_at, owner) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (document_id, name, data, doc["pages_total"], doc["pages_read"],
                     json.dumps(doc["page_images"]), _now(), owner))
        for i, it in enumerate(doc["items"]):
            table = json.dumps(it["table"])
            assessment = json.dumps({k: v for k, v in it.items() if k not in ("page", "table")})
            con.execute("INSERT INTO tables (id, document_id, position, page, original, current, assessment) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (uuid.uuid4().hex, document_id, i, it["page"], table, table, assessment))
    return document_id


def _locked(con: sqlite3.Connection, owner: str, table_id: str, version: int) -> sqlite3.Row:
    row = con.execute("SELECT t.* FROM tables t JOIN documents d ON d.id = t.document_id "
                      "WHERE t.id = ? AND d.owner = ?", (table_id, owner)).fetchone()
    if row is None:
        raise NotFound("That table no longer exists.")
    if row["version"] != version:
        raise Conflict("This table was changed in another tab. The latest version is shown now.")
    return row


def _reload(con: sqlite3.Connection, table_id: str) -> dict:
    return _item(con, con.execute("SELECT * FROM tables WHERE id = ?", (table_id,)).fetchone())


def correct(owner: str, table_id: str, version: int,
            apply: Callable[[dict, dict], tuple[dict, dict]], assess: Callable[[dict], dict]) -> dict:
    """Apply one correction, re-check, log it and withdraw any sign-off, all in one step.

    apply(original, current) -> (new table, log entry);  assess(table) -> assessment
    """
    with _db(write=True) as con:
        row = _locked(con, owner, table_id, version)
        table, log = apply(json.loads(row["original"]), json.loads(row["current"]))
        if log["old"] != log["new"]:
            con.execute("UPDATE tables SET current = ?, assessment = ?, reviewed_at = NULL, "
                        "version = version + 1 WHERE id = ?",
                        (json.dumps(table), json.dumps(assess(table)), table_id))
            con.execute("INSERT INTO corrections (table_id, key, place, old, new, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (table_id, log["key"], log["where"], log["old"], log["new"], _now()))
        return _reload(con, table_id)


def set_reviewed(owner: str, table_id: str, version: int, reviewed: bool) -> dict:
    with _db(write=True) as con:
        _locked(con, owner, table_id, version)
        con.execute("UPDATE tables SET reviewed_at = ?, version = version + 1 WHERE id = ?",
                    (_now() if reviewed else None, table_id))
        return _reload(con, table_id)


def delete_document(owner: str, document_id: str) -> None:
    """Permanently delete a document with its tables and corrections."""
    with _db(write=True) as con:
        if con.execute("DELETE FROM documents WHERE id = ? AND owner = ?", (document_id, owner)).rowcount == 0:
            raise NotFound("That document no longer exists.")


# ---------------------------------------------------------------- self-check

def _self_check() -> None:
    import tempfile
    from concurrent.futures import ThreadPoolExecutor

    before = os.environ.get("TABULENS_DB")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "new folder" / "test.db"
        os.environ["TABULENS_DB"] = str(path)
        try:
            secret = b"SECRET-FILE-CONTENT" * 500
            good = {"validation": {}, "review": {"state": "verified", "reasons": []}, "analytics": {"anomalies": []}}
            todo = {**good, "review": {"state": "needs_review", "reasons": ["why"]}}
            doc = {"pages_total": 3, "pages_read": 3, "page_images": {2: "img"},
                   "items": [{"page": 2, "table": {"v": "a"}, **todo}, {"page": 3, "table": {"v": "z"}, **good}]}

            # Many threads opening a brand-new database at once.
            with ThreadPoolExecutor(8) as pool:
                ids = list(pool.map(lambda i: save_document("me", f"{i}.pdf", secret, doc), range(8)))
            assert len(set(ids)) == 8 and len(list_documents("me")) == 8
            for i in ids[1:]:
                delete_document("me", i)
            d = get_document("me", ids[0])
            assert d["page_images"] == {"2": "img"} and [i["page"] for i in d["items"]] == [2, 3]
            assert get_file("me", ids[0])[1] == secret
            assert [w["index"] for w in list_documents("me")[0]["waiting"]] == [0]

            def change(to):
                return lambda original, current: (
                    {"v": to}, {"key": "k", "where": "cell", "old": current["v"], "new": to})

            t = d["items"][0]
            signed = set_reviewed("me", t["id"], 1, True)
            assert signed["reviewed"] and signed["version"] == 2 and list_documents("me")[0]["waiting"] == []
            one = correct("me", t["id"], 2, change("b"), lambda _: good)
            assert not one["reviewed"] and one["table"] == {"v": "b"}                  # sign-off withdrawn
            assert len(list_documents("me")[0]["waiting"]) == 1                            # corrected: needs sign-off
            assert correct("me", t["id"], 3, change("b"), lambda _: good)["version"] == 3    # no change, no log
            two = correct("me", t["id"], 3, change("c"), lambda _: good)
            assert two["corrections"] == [{"key": "k", "where": "cell", "from": "a", "to": "c"}], two
            undone = correct("me", t["id"], 4, change("a"), lambda _: todo)
            assert undone["corrections"] == []
            with _db() as con:
                assert con.execute("SELECT COUNT(*) FROM corrections").fetchone()[0] == 3       # log keeps all
                assert json.loads(con.execute("SELECT original FROM tables WHERE id = ?",
                                              (t["id"],)).fetchone()[0]) == {"v": "a"}

            for stale in (lambda: correct("me", t["id"], 1, change("x"), lambda _: good),
                          lambda: set_reviewed("me", t["id"], 1, True)):
                try:
                    stale()
                except Conflict:
                    continue
                raise AssertionError("an out-of-date change was accepted")

            def failing(_):
                raise ValueError("assessment failed")
            try:
                correct("me", t["id"], 5, change("x"), failing)
            except ValueError:
                pass
            assert get_document("me", ids[0])["items"][0] == undone                          # nothing half-saved

            # Someone else sees nothing and can change nothing.
            save_document("other", "theirs.pdf", b"x", doc)
            assert len(list_documents("other")) == 1 and [x["id"] for x in list_documents("me")] == [ids[0]]
            assert {x["document_id"] for x in all_tables("me")} == {ids[0]}
            for refused in (lambda: get_document("other", ids[0]), lambda: get_file("other", ids[0]),
                            lambda: all_tables("other", ids[0]), lambda: delete_document("other", ids[0]),
                            lambda: set_reviewed("other", t["id"], 5, True),
                            lambda: correct("other", t["id"], 5, change("x"), lambda _: good)):
                try:
                    refused()
                except NotFound:
                    continue
                raise AssertionError("someone else's document was reached")
            assert get_document("me", ids[0])["items"][0] == undone
            delete_document("other", list_documents("other")[0]["id"])

            # Two tabs saving at the same moment: exactly one wins.
            def race(v):
                try:
                    correct("me", t["id"], 5, change(v), lambda _: good)
                    return True
                except Conflict:
                    return False
            with ThreadPoolExecutor(2) as pool:
                assert sorted(pool.map(race, ["p", "q"])) == [False, True]

            delete_document("me", ids[0])
            with _db() as con:
                for name in ("documents", "tables", "corrections"):
                    assert con.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0] == 0, name
            assert b"SECRET-FILE-CONTENT" not in path.read_bytes()                     # really erased
            for gone in (get_document, get_file, delete_document):
                try:
                    gone("me", ids[0])
                except NotFound:
                    continue
                raise AssertionError("a deleted document was found")

            # A database from before owners keeps its documents, for the person at this computer.
            old = Path(tmp) / "old.db"
            os.environ["TABULENS_DB"] = str(old)
            con = sqlite3.connect(old)
            con.executescript(SCHEMA.replace(", owner TEXT NOT NULL", "").replace("CREATE INDEX documents_owner ON documents(owner);", "")
                              + "INSERT INTO documents VALUES ('a', 'old.pdf', x'00', 1, 1, '{}', 'then'); PRAGMA user_version = 1;")
            con.close()
            with ThreadPoolExecutor(8) as pool:                                        # opened by many threads at once
                assert all(len(x) == 1 for x in pool.map(list_documents, [LOCAL] * 8))
            assert list_documents("me") == [] and get_file(LOCAL, "a") == ("old.pdf", b"\0")
        finally:
            os.environ.pop("TABULENS_DB")
            if before is not None:
                os.environ["TABULENS_DB"] = before
    print("store self-check passed")


if __name__ == "__main__":
    _self_check()

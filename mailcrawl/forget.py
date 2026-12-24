# SPDX-License-Identifier: MIT
"""Forget the mail an agent fetched, when the owner disconnects or revokes the provider app (ADR 0003).

Every message whose door is still `agent-fetch` has no owner-export copy, because an export of the same message
moves the row to `owner-export`. Those rows go, with their raw files, search rows, derived data and the threads
they leave empty.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from mailcrawl.ingest import _recompute_threads
from mailcrawl.ledger import append_ledger, erase_message_ids
from mailcrawl.paths import names_file
from mailcrawl.schema import DERIVED_TABLES, NEXT_CHANGE
from mailcrawl.store import _attachment_text

VECTOR_TABLES = ("vec_classification", "vec_search", "vec_image")
FTS_TABLES = ("msg_fts", "msg_trigram")
THREAD_TABLES = ("decisions", "thread_mutes")


@dataclass(frozen=True)
class Forgotten:
    messages: int
    threads_emptied: int
    threads_kept: int
    raw_files: int
    image_files: int
    ledger_entries: int


def forget_agent_fetch(conn: sqlite3.Connection, account_id: int, raw_dir: Path, *, apply: bool) -> Forgotten:
    names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master")}
    if apply and names & set(VECTOR_TABLES):
        from mailcrawl.vectors import require_vec

        require_vec(conn)
    if apply:
        conn.execute("PRAGMA secure_delete = ON")
        conn.execute("BEGIN IMMEDIATE")
    try:
        found = _found(conn, account_id, raw_dir)
        if apply and found.rows:
            _remove(conn, found, names, account_id)
        if apply:
            conn.execute("DELETE FROM cursors WHERE account_id=? AND stream='gmail-mcp-sync'", (account_id,))
            conn.execute("COMMIT")
    except BaseException:
        if apply:
            conn.execute("ROLLBACK")
        raise
    result = Forgotten(
        len(found.rows),
        len(found.emptied),
        len(found.threads) - len(found.emptied),
        sum(1 for path in found.files if path.exists()),
        sum(1 for path in found.images if path.exists()),
        found.ledger_entries,
    )
    if apply:
        for path in (*found.files, *found.images):
            path.unlink(missing_ok=True)
    return result


@dataclass(frozen=True)
class _Found:
    rows: list[tuple[int, int, int | None]]
    threads: list[int]
    emptied: list[int]
    files: list[Path]
    images: list[Path]
    ids: set[str]
    ledger_entries: int


def _found(conn: sqlite3.Connection, account_id: int, raw_dir: Path) -> _Found:
    selected = conn.execute(
        "SELECT msg_pk, thread_pk, sender_id, raw_path, gmail_message_id FROM messages"
        " WHERE account_id = ? AND door = 'agent-fetch'",
        (account_id,),
    ).fetchall()
    ids = {str(row[4]) for row in selected}
    rows = [(int(row[0]), int(row[1]), None if row[2] is None else int(row[2])) for row in selected]
    threads = sorted({row[1] for row in rows})
    emptied = [
        pk
        for pk in threads
        if conn.execute("SELECT 1 FROM messages WHERE thread_pk = ? AND door != 'agent-fetch' LIMIT 1", (pk,)).fetchone() is None
    ]
    images = conn.execute(
        "SELECT DISTINCT attachments.stored_path FROM attachments JOIN messages ON messages.msg_pk = attachments.msg_pk"
        " WHERE messages.account_id = ? AND messages.door = 'agent-fetch' AND attachments.stored_path IS NOT NULL",
        (account_id,),
    ).fetchall()
    image_dir = raw_dir.parent / "images"
    owned = [path for path in (_owned(row[0], image_dir) for row in images) if path is not None]
    return _Found(
        rows,
        threads,
        emptied,
        [path for path in (_owned(row[3], raw_dir) for row in selected) if path is not None],
        [path for path in owned if not _used_elsewhere(conn, path, raw_dir.parent)],
        ids,
        erase_message_ids(conn, account_id, ids, apply=False),
    )


def _remove(conn: sqlite3.Connection, found: _Found, names: set[str], account_id: int) -> None:
    for msg_pk, _thread_pk, _sender in found.rows:
        _unindex(conn, msg_pk)
        conn.execute("DELETE FROM messages WHERE msg_pk = ?", (msg_pk,))
    for table in FTS_TABLES:
        if table in names:
            conn.execute(f"INSERT INTO {table}({table}) VALUES ('optimize')")
    marks = ",".join("?" * len(found.threads))
    for table in (*DERIVED_TABLES, *VECTOR_TABLES):
        if table in names:
            conn.execute(f"DELETE FROM {table} WHERE thread_pk IN ({marks})", found.threads)
    if found.emptied:
        gone = ",".join("?" * len(found.emptied))
        for table in THREAD_TABLES:
            if table in names:
                conn.execute(f"DELETE FROM {table} WHERE thread_pk IN ({gone})", found.emptied)
        conn.execute(f"DELETE FROM threads WHERE thread_pk IN ({gone})", found.emptied)
    _recompute_threads(conn, account_id)
    for thread_pk in found.threads:
        if thread_pk not in found.emptied:
            conn.execute(f"UPDATE threads SET change_seq = {NEXT_CHANGE} WHERE thread_pk = ?", (thread_pk,))
    for sender_id in sorted({sender for _msg, _thread, sender in found.rows if sender is not None}):
        conn.execute(
            "DELETE FROM senders WHERE sender_id = ?"
            " AND NOT EXISTS (SELECT 1 FROM messages WHERE messages.sender_id = senders.sender_id)"
            " AND NOT EXISTS (SELECT 1 FROM sender_decisions WHERE sender_decisions.sender_id = senders.sender_id)",
            (sender_id,),
        )
    erase_message_ids(conn, account_id, found.ids, apply=True)
    append_ledger(
        conn,
        account_id=account_id,
        action="forget",
        ref=None,
        detail={"ledger_entries": found.ledger_entries, "messages": len(found.rows)},
    )


def _used_elsewhere(conn: sqlite3.Connection, image: Path, home: Path) -> bool:
    name = image.name
    kept = conn.execute(
        "SELECT attachments.stored_path FROM attachments JOIN messages ON messages.msg_pk = attachments.msg_pk"
        " WHERE substr(attachments.stored_path, -length(?)) = ? AND messages.door != 'agent-fetch'",
        (name, name),
    ).fetchall()
    if names_file((row[0] for row in kept), image):
        return True
    own = Path(str(conn.execute("PRAGMA database_list").fetchone()[2])).resolve()
    for other in sorted(home.glob("*.db")):
        if other.resolve() == own:
            continue
        peer = sqlite3.connect(f"{other.resolve().as_uri()}?mode=ro", uri=True)
        try:
            rows = peer.execute(
                "SELECT stored_path FROM attachments WHERE substr(stored_path, -length(?)) = ?", (name, name)
            ).fetchall()
            if names_file((row[0] for row in rows), image):
                return True
        except sqlite3.DatabaseError:
            return True
        finally:
            peer.close()
    return False


def _owned(raw_path: object, raw_dir: Path) -> Path | None:
    if not isinstance(raw_path, str) or not raw_path:
        return None
    path = Path(raw_path)
    try:
        path.resolve().relative_to(raw_dir.resolve())
    except ValueError:
        return None
    return path


def _unindex(conn: sqlite3.Connection, msg_pk: int) -> None:
    subject, body, sender = conn.execute(
        "SELECT subject, body_text, from_hdr FROM messages WHERE msg_pk = ?", (msg_pk,)
    ).fetchone()
    attachment_text = _attachment_text(conn, msg_pk)
    for table in ("msg_fts", "msg_trigram"):
        conn.execute(
            f"INSERT INTO {table}({table}, rowid, subject, body_text, from_hdr, attachment_text) VALUES ('delete', ?, ?, ?, ?, ?)",
            (msg_pk, subject or "", body or "", sender or "", attachment_text),
        )

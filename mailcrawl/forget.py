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

from mailcrawl.schema import DERIVED_TABLES
from mailcrawl.store import _attachment_text

VECTOR_TABLES = ("vec_classification", "vec_search", "vec_image")
THREAD_TABLES = ("decisions", "thread_mutes")


@dataclass(frozen=True)
class Forgotten:
    messages: int
    threads_emptied: int
    threads_kept: int
    raw_files: int


def forget_agent_fetch(conn: sqlite3.Connection, account_id: int, raw_dir: Path, *, apply: bool) -> Forgotten:
    rows = conn.execute(
        "SELECT msg_pk, thread_pk, raw_path FROM messages WHERE account_id = ? AND door = 'agent-fetch'", (account_id,)
    ).fetchall()
    threads = sorted({int(row[1]) for row in rows})
    emptied = [
        pk
        for pk in threads
        if conn.execute("SELECT 1 FROM messages WHERE thread_pk = ? AND door != 'agent-fetch' LIMIT 1", (pk,)).fetchone() is None
    ]
    files = [path for path in (_owned(row[2], raw_dir) for row in rows) if path is not None]
    result = Forgotten(len(rows), len(emptied), len(threads) - len(emptied), sum(1 for path in files if path.exists()))
    if not apply or not rows:
        return result
    names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master")}
    if names & set(VECTOR_TABLES):
        from mailcrawl.vectors import require_vec

        require_vec(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        for msg_pk, _thread_pk, _raw in rows:
            _unindex(conn, int(msg_pk))
            conn.execute("DELETE FROM messages WHERE msg_pk = ?", (int(msg_pk),))
        marks = ",".join("?" * len(threads))
        for table in (*DERIVED_TABLES, *VECTOR_TABLES):
            if table in names:
                conn.execute(f"DELETE FROM {table} WHERE thread_pk IN ({marks})", threads)
        if emptied:
            gone = ",".join("?" * len(emptied))
            for table in THREAD_TABLES:
                if table in names:
                    conn.execute(f"DELETE FROM {table} WHERE thread_pk IN ({gone})", emptied)
            conn.execute(f"DELETE FROM threads WHERE thread_pk IN ({gone})", emptied)
        conn.execute(
            f"UPDATE threads SET msg_count = (SELECT count(*) FROM messages WHERE messages.thread_pk = threads.thread_pk)"
            f" WHERE thread_pk IN ({marks})",
            threads,
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    for path in files:
        path.unlink(missing_ok=True)
    return result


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

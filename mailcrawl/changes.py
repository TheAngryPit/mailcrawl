# SPDX-License-Identifier: MIT
"""Threads the archive changed after a change number, oldest change first."""

from __future__ import annotations

import sqlite3

from mailcrawl.paths import UsageError


def changed_threads(conn: sqlite3.Connection, since: int, limit: int) -> dict[str, object]:
    if since < 0:
        raise UsageError("changed-since needs a change number of 0 or more")
    if limit < 1:
        raise UsageError("limit needs a positive count")
    rows = conn.execute(
        """
        SELECT
          'gmail:' || accounts.alias || '/' || threads.gmail_thread_id AS thread_key,
          threads.change_seq AS change,
          threads.msg_count AS msg_count,
          threads.first_msg_at AS first_msg_at,
          threads.last_msg_at AS last_msg_at,
          threads.subject_norm AS subject_norm
        FROM threads JOIN accounts ON accounts.account_id = threads.account_id
        WHERE threads.change_seq > ?
        ORDER BY threads.change_seq
        LIMIT ?
        """,
        (since, limit),
    ).fetchall()
    listed = [dict(row) for row in rows]
    return {"next": listed[-1]["change"] if listed else since, "threads": listed}

# SPDX-License-Identifier: MIT
"""One thread in the Gmail API thread shape OpenClaw Knowledge's `gmail-normalize.mjs` reads.

The message body is the stored `body_text_raw`, as one `text/plain` part, so `gmail-normalize.mjs`
reads the same text `mailcrawl thread` reads, and the scribe's triage and message rows follow from it.
Attachments appear as parts with a filename and no data. The thread's `historyId` is its change number.
"""

from __future__ import annotations

import base64
import sqlite3
from email.utils import format_datetime
from datetime import datetime, timezone

from mailcrawl.contract import GMAIL_LABEL_SQL
from mailcrawl.paths import UsageError
from mailcrawl.schema import TEXT_RULE

_HEADERS = (
    ("From", "from_hdr"),
    ("To", "to_hdr"),
    ("Cc", "cc_hdr"),
    ("Reply-To", "reply_to_hdr"),
    ("Subject", "subject"),
    ("Message-ID", "rfc822_message_id"),
    ("In-Reply-To", "in_reply_to"),
)
_STORED_HEADERS = {
    "list-unsubscribe": "List-Unsubscribe",
    "list-id": "List-Id",
    "precedence": "Precedence",
    "auto-submitted": "Auto-Submitted",
    "references": "References",
}


def gmail_thread(conn: sqlite3.Connection, thread_id: str, *, owner_only: bool = False) -> tuple[dict[str, object], int]:
    found = conn.execute(
        "SELECT thread_pk, change_seq FROM threads WHERE gmail_thread_id = ?", (thread_id,)
    ).fetchone()
    if found is None:
        raise UsageError("thread not found")
    thread_pk, change = int(found[0]), found[1]
    columns = ", ".join(column for _, column in _HEADERS)
    rows = conn.execute(
        f"SELECT msg_pk, gmail_message_id, internal_date, gmail_history_id, COALESCE(body_text_raw, body_text), text_rule, {columns}, door"
        " FROM messages WHERE thread_pk = ? ORDER BY internal_date, gmail_message_id",
        (thread_pk,),
    ).fetchall()
    if owner_only and any(row[-1] != "owner-export" for row in rows):
        raise UsageError("selected thread contains mail outside the owner export")
    messages = []
    older = 0
    for row in rows:
        msg_pk, message_id, internal = int(row[0]), str(row[1]), row[2]
        if internal is None:
            raise UsageError(f"message {message_id} has no time")
        headers = [{"name": "Date", "value": format_datetime(datetime.fromtimestamp(int(internal), tz=timezone.utc))}]
        for (name, _), value in zip(_HEADERS, row[6:]):
            if value:
                headers.append({"name": name, "value": str(value)})
        for name, value in conn.execute("SELECT name, value FROM headers WHERE msg_pk = ? ORDER BY name", (msg_pk,)):
            if name in _STORED_HEADERS:
                headers.append({"name": _STORED_HEADERS[name], "value": str(value)})
        body = str(row[4] or "").encode("utf-8")
        parts: list[dict[str, object]] = [
            {
                "partId": "0",
                "mimeType": "text/plain",
                "filename": "",
                "headers": [{"name": "Content-Type", "value": 'text/plain; charset="utf-8"'}],
                "body": {"size": len(body), "data": base64.urlsafe_b64encode(body).decode("ascii")},
            }
        ]
        for index, (filename, mime) in enumerate(
            conn.execute(
                "SELECT filename, mime_type FROM attachments WHERE msg_pk = ? AND filename IS NOT NULL AND filename <> ''"
                " ORDER BY att_pk",
                (msg_pk,),
            ),
            start=1,
        ):
            parts.append(
                {
                    "partId": str(index),
                    "mimeType": str(mime or "application/octet-stream"),
                    "filename": str(filename),
                    "headers": [],
                    "body": {"size": 0},
                }
            )
        labels = [
            str(label[0])
            for label in conn.execute(
                "SELECT message_labels.gmail_label_id FROM message_labels JOIN labels"
                " ON labels.account_id = message_labels.account_id AND labels.gmail_label_id = message_labels.gmail_label_id"
                f" WHERE message_labels.msg_pk = ? AND {GMAIL_LABEL_SQL} ORDER BY message_labels.rowid",
                (msg_pk,),
            )
        ]
        older += "DRAFT" not in labels and row[5] != TEXT_RULE
        message: dict[str, object] = {
            "id": message_id,
            "threadId": thread_id,
            "labelIds": labels,
            "internalDate": str(int(internal) * 1000),
            "payload": {"partId": "", "mimeType": "multipart/mixed", "filename": "", "headers": headers, "body": {"size": 0}, "parts": parts},
        }
        if row[3]:
            message["historyId"] = str(row[3])
        messages.append(message)
    thread: dict[str, object] = {"id": thread_id, "messages": messages}
    if change is not None:
        thread["historyId"] = str(change)
    return thread, older

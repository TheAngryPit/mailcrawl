# SPDX-License-Identifier: MIT
"""One thread as the message rows OpenClaw Knowledge's `gmail-normalize.mjs messages` writes.

Ported from openclaw/openclaw `extensions/knowledge/skills/knowledge-source-ingest/scripts/gmail-normalize.mjs`
at 4db56b1021bcc7db6e78621ed8a50e0bdc99156c (MIT): `addresses()`, `AUTOMATED`, `CALENDAR_SUBJECT`,
`withoutQuotes()` and `messageRows()`. The pinned output is `testdata/contracts/knowledge-gmail-normalize-4db56b1.jsonl`.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from typing import NamedTuple
from datetime import datetime, timezone

from mailcrawl.contract import GMAIL_LABEL_SQL
from mailcrawl.paths import UsageError
from mailcrawl.schema import TEXT_RULE

_ADDRESS = re.compile(r'(?:"([^"]*)"|([^,<>"]*?))\s*<([^<>\s]+@[^<>\s]+)>|([^\s,<>"]+@[^\s,<>"]+)')
_AUTOMATED = re.compile(
    r"^(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|donotreply|noresponder|notifications?|notificaciones|notificacoes"
    r"|mailer-daemon|postmaster|calendar-notification|ne-pas-repondre|keine-antwort|bounces?)(?:[+-].*)?$",
    re.IGNORECASE,
)
_CALENDAR_SUBJECT = re.compile(
    r"^(?:Invitation|Updated invitation|Accepted|Declined|Tentative|Canceled event|Cancelled event"
    r"|Invitation from Google Calendar)(?: \(.*?\))?:"
)
_QUOTE = re.compile(r"^\s*>")

@dataclass(frozen=True)
class _Message:
    message_id: str
    at_ms: int
    labels: list[str]
    author: tuple[str, str]
    to: list[str]
    cc: list[str]
    subject: str
    owner: bool
    content: str
    removed: int
    rfc_id: str | None
    in_reply_to: str | None
    bot: bool
    attachments: list[str]
    current: bool


def addresses(text: str | None) -> list[tuple[str, str]]:
    found = []
    for match in _ADDRESS.finditer(text or ""):
        address = (match.group(3) or match.group(4)).lower()
        name = match.group(1) if match.group(1) is not None else (match.group(2) or "")
        name = name.strip()
        found.append((name if name and name.lower() != address else "", address))
    return found


def automated(address: str) -> bool:
    return _AUTOMATED.match(address.split("@")[0]) is not None


def without_quotes(text: str) -> tuple[str, int]:
    lines = re.sub(r"\r\n?", "\n", text).split("\n")

    def quoted(start: int) -> bool:
        for line in lines[start:]:
            if line.strip():
                return _QUOTE.match(line) is not None
        return False

    kept: list[str] = []
    removed = 0
    index = 0
    while index < len(lines):
        line = lines[index]
        following = lines[index + 1] if index + 1 < len(lines) else ""
        if _QUOTE.match(line):
            removed += 1
            index += 1
        elif re.match(r"^\s*On\b.*\bwrote:\s*$", line) and quoted(index + 1):
            removed += 1
            index += 1
        elif re.match(r"^\s*On\b", line) and re.search(r"\bwrote:\s*$", following) and quoted(index + 2):
            removed += 2
            index += 2
        else:
            kept.append(line)
            index += 1
    content = re.sub(r"^\n+", "", re.sub(r"\s+$", "", "\n".join(kept)))
    return content, removed


def canonical_sha256(payload: dict[str, object]) -> str:
    source = {key: value for key, value in payload.items() if key not in ("author_name", "labels")}
    canonical = json.dumps(dict(sorted(source.items())), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ThreadRead(NamedTuple):
    rows: list[dict[str, object]]
    older_rule_messages: int


def thread_rows(conn: sqlite3.Connection, account: str, thread_id: str) -> ThreadRead:
    found = conn.execute("SELECT thread_pk FROM threads WHERE gmail_thread_id = ?", (thread_id,)).fetchone()
    if found is None:
        raise UsageError("thread not found")
    owner = account.strip().lower()
    messages = [m for m in _messages(conn, int(found[0]), owner) if "DRAFT" not in m.labels]
    messages.sort(key=lambda m: (m.at_ms, m.message_id))
    by_rfc = {m.rfc_id: m.message_id for m in messages if m.rfc_id}

    def item(message_id: str) -> str:
        return thread_id + "/" + message_id

    rows = []
    for message in messages:
        occurred = _iso(message.at_ms)
        reply = by_rfc.get(message.in_reply_to) if message.in_reply_to else None
        name, address = message.author
        payload: dict[str, object] = {
            "account": owner,
            "gmail_thread_id": thread_id,
            "message_id": message.message_id,
            "author_id": address or "unknown",
            "author_name": name or address or "unknown",
            "author_bot": 1 if message.bot else 0,
            "by_owner": 1 if message.owner else 0,
            "to": message.to,
            "cc": message.cc,
            "subject": message.subject,
            "message_type": "calendar" if _CALENDAR_SUBJECT.match(message.subject) else "email",
            "created_at": occurred,
            "edited_at": None,
            "deleted_at": None,
            "content": message.content,
            "quoted_lines_removed": message.removed,
            "reply_to_message_id": item(reply) if reply else None,
            "has_attachments": 1 if message.attachments else 0,
            "attachments": "|".join(message.attachments) or None,
            "labels": message.labels,
        }
        rows.append(
            {
                "id": item(message.message_id),
                "occurred_at": occurred,
                "payload": payload,
                "sha256": canonical_sha256(payload),
            }
        )
    return ThreadRead(rows, sum(1 for message in messages if not message.current))


OLDER_RULE_EXIT = 4


def older_rule_note(count: int, thread_id: str) -> str:
    return (
        f"{count} message(s) in thread {thread_id} were stored by an older text rule, so a quote in them"
        " may be credited to their sender. They refresh only when the source that stored them brings them in again:"
        " a Takeout reimport for messages stored from Takeout, or a gog export or `mailcrawl fetch` with the same"
        " message bytes for messages stored from either of those. A Takeout import does not refresh a message a gog"
        " export or a fetch stored, and a copy whose bytes differ refreshes nothing."
    )


def _messages(conn: sqlite3.Connection, thread_pk: int, owner: str) -> list[_Message]:
    has_rule = "text_rule" in {str(row[1]) for row in conn.execute("PRAGMA table_info(messages)")}
    rule = "text_rule" if has_rule else "NULL"
    rows = conn.execute(
        "SELECT msg_pk, gmail_message_id, internal_date, is_from_me, from_hdr, to_hdr, cc_hdr, subject,"
        " COALESCE(body_text_raw, body_text), rfc822_message_id, in_reply_to, reply_to_hdr, "
        + rule
        + " FROM messages WHERE thread_pk = ? ORDER BY msg_pk",
        (thread_pk,),
    ).fetchall()
    found = []
    for row in rows:
        msg_pk, message_id = int(row[0]), str(row[1])
        if row[2] is None:
            raise UsageError(f"message {message_id} has no time")
        labels = [
            str(label[0])
            for label in conn.execute(
                "SELECT message_labels.gmail_label_id FROM message_labels JOIN labels"
                " ON labels.account_id = message_labels.account_id AND labels.gmail_label_id = message_labels.gmail_label_id"
                f" WHERE message_labels.msg_pk = ? AND {GMAIL_LABEL_SQL} ORDER BY message_labels.rowid",
                (msg_pk,),
            )
        ]
        files = [
            str(name[0])
            for name in conn.execute(
                "SELECT filename FROM attachments WHERE msg_pk = ? AND filename IS NOT NULL AND filename <> '' ORDER BY att_pk",
                (msg_pk,),
            )
        ]
        author = (addresses(row[4]) or [("", "")])[0]
        content, removed = without_quotes(str(row[8] or ""))
        found.append(
            _Message(
                message_id=message_id,
                at_ms=int(row[2]) * 1000,
                labels=labels,
                author=author,
                to=[address for _, address in addresses(row[5])],
                cc=[address for _, address in addresses(row[6])],
                subject=str(row[7] or "").strip(),
                owner=bool(row[3]) or author[1] == owner or "SENT" in labels,
                content=content,
                removed=removed,
                rfc_id=_trimmed(row[9]),
                in_reply_to=_trimmed(row[10]),
                bot=automated(author[1]) or automated((addresses(row[11]) or [("", "")])[0][1]),
                attachments=files,
                current=row[12] == TEXT_RULE,
            )
        )
    return found


def _trimmed(value: object) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _iso(at_ms: int) -> str:
    moment = datetime.fromtimestamp(at_ms / 1000, tz=timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at_ms % 1000:03d}Z"

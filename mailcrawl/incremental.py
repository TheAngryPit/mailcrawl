# SPDX-License-Identifier: MIT
"""Select a bounded, complete set of Gmail MCP messages for an archive."""

import hashlib
import json
import re

from mailcrawl import agentfetch as f
from mailcrawl.clock import as_of
from mailcrawl.ingest import import_agent_fetch
from mailcrawl.paths import UsageError
from mailcrawl.store import UnsupportedSchema

_ID = re.compile(r"[0-9a-f]{1,32}\Z")
_EXCLUDED = frozenset({"DRAFT", "TRASH", "SPAM", "CHAT"})
_LOOKUP_BATCH = 400


def _interval(start: int, end: int) -> None:
    if type(start) is not int or type(end) is not int or not 0 < start < end:
        raise ValueError("invalid interval")


def _id(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def discover(call, start: int, end: int) -> list[str]:
    _interval(start, end)
    query = f"after:{start-1} before:{end} -in:drafts -in:chats -in:spam -in:trash"
    params = {"query": query, "pageSize": f.PAGE_SIZE, "view": "THREAD_VIEW_IDS_ONLY"}
    found = {}
    tokens = set()
    pages = set()
    for page in range(f.MAX_PAGES):
        value = call(f.MCP_SEARCH, params.copy())
        if not isinstance(value, dict) or value.get("omittedContent"):
            raise UnsupportedSchema("incomplete thread search")
        if not value:
            return list(found)
        if "nextPageToken" in value and not f._text(value["nextPageToken"]):
            raise UnsupportedSchema("incomplete thread search")
        ids, token = f._mcp_search(value)
        if not all(_id(item) for item in ids):
            raise UnsupportedSchema("invalid thread id")
        if not ids and not token and ("threads" not in value or value.get("resultCountEstimate")):
            raise UnsupportedSchema("ambiguous empty search")
        signature = tuple(ids)
        if signature and signature in pages:
            raise UnsupportedSchema("repeated thread search page")
        pages.add(signature)
        found.update(dict.fromkeys(ids))
        if not token:
            return list(found)
        if token in tokens:
            raise UnsupportedSchema("thread search pagination cycle")
        tokens.add(token)
        params["pageToken"] = token
    raise UnsupportedSchema("thread page budget exceeded")


def select(thread: dict, tid: str, start: int, end: int) -> list[str]:
    _interval(start, end)
    if not _id(tid) or not isinstance(thread, dict) or thread.get("omittedContent") or "nextPageToken" in thread:
        raise UnsupportedSchema("incomplete thread")
    ids = f._mcp_thread_ids(thread, tid)
    count = thread.get("messageCount")
    if type(count) is not int or count < 1 or count != len(ids) or len(set(ids)) != count:
        raise UnsupportedSchema("incomplete thread messages")
    selected = []
    for item in thread["messages"]:
        mid, labels, timestamp = item.get("id"), item.get("labelIds"), item.get("internalDate")
        if (item.get("omittedContent") or not _id(mid) or item.get("threadId") != tid or not isinstance(labels, list)
                or not all(f._text(label) for label in labels)):
            raise UnsupportedSchema("invalid thread message")
        if isinstance(timestamp, str) and timestamp.isascii() and timestamp.isdecimal() and len(timestamp) <= 16:
            timestamp = int(timestamp)
        if type(timestamp) is not int or not 0 < timestamp < 10**16:
            raise UnsupportedSchema("invalid message timestamp")
        if start * 1000 <= timestamp < end * 1000 and not _EXCLUDED.intersection(labels):
            selected.append(mid)
    return selected


def _cursor(conn, account):
    row = conn.execute("SELECT value FROM cursors WHERE account_id=? AND stream='gmail-mcp-sync'", (account,)).fetchone()
    return None if row is None else row[0]


def _missing(conn, account, ids):
    ids = list(ids)
    if len(ids) == 1:
        return [] if conn.execute(
            "SELECT 1 FROM messages WHERE account_id=? AND gmail_message_id=?", (account, ids[0])
        ).fetchone() else ids
    present = set()
    for start in range(0, len(ids), _LOOKUP_BATCH):
        batch = ids[start:start + _LOOKUP_BATCH]
        placeholders = ",".join("?" for _ in batch)
        rows = conn.execute(
            "SELECT gmail_message_id FROM messages WHERE account_id=? "
            f"AND gmail_message_id IN ({placeholders})", (account, *batch)
        )
        present.update(row[0] for row in rows)
    return [mid for mid in ids if mid not in present]


def _advance(conn, account, previous, cursor, ids):
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if _cursor(conn, account) != previous or _missing(conn, account, ids):
            raise UnsupportedSchema("archive changed during sync")
        conn.execute(
            "INSERT INTO cursors(account_id,stream,value,updated_at) VALUES(?,'gmail-mcp-sync',?,?) "
            "ON CONFLICT(account_id,stream) DO UPDATE SET value=excluded.value,updated_at=excluded.updated_at",
            (account, json.dumps(cursor, sort_keys=True), cursor["through"]),
        )


def sync_account_id(conn, alias: str, email: str) -> int:
    row = conn.execute("SELECT account_id,email_hash FROM accounts WHERE alias=?", (alias,)).fetchone()
    if not row or row[1] != hashlib.sha256(email.strip().lower().encode()).hexdigest():
        raise UsageError("sync requires the matching initialized archive")
    return row[0]


def sync(conn, *, alias, email, aliases, taxonomy_path, raw_dir, call, source, since, until):
    """Confirm a closed set of Gmail IDs in SQLite before advancing the exclusive upper bound."""
    account = sync_account_id(conn, alias, email)
    previous = _cursor(conn, account)
    if previous is None:
        if since is None:
            raise UsageError("first sync requires --since in Unix seconds")
        floor = start = since
    else:
        saved = json.loads(previous)
        if not isinstance(saved, dict) or saved.get("source") != source:
            raise UsageError("sync connection differs from the original connection")
        floor, through = saved.get("since"), saved.get("through")
        _interval(floor, through)
        if since is not None and since != floor:
            raise UsageError("omit --since to resume the existing sync")
        if until < through:
            raise UsageError("sync cannot move backwards")
        start = max(floor, through - 600)
    _interval(start, until)
    if until > as_of(None):
        raise UsageError("sync cannot advance into the future")
    ids = {}
    threads = discover(call, start, until)
    for tid in threads:
        metadata = call(f.MCP_THREAD, {"threadId": tid, "messageFormat": "METADATA_ONLY"})
        for mid in select(metadata, tid, start, until):
            if mid in ids:
                raise UnsupportedSchema("message in multiple threads")
            ids[mid] = tid
    missing = _missing(conn, account, ids)
    if len(missing) > f.MAX_RESULTS:
        raise UsageError("too many new messages for one sync, shorten the interval with --until")
    added = 0
    if missing:
        labels = f._mcp_labels(call(f.MCP_LABELS, {}))
        fetched = []
        for mid in missing:
            record, data = f._mcp_message(call, mid, raw_dir)
            if (record.gmail_thread_id != ids[mid] or _EXCLUDED.intersection(record.label_ids)
                    or not start <= record.internal_date < until):
                raise UnsupportedSchema("message changed during sync")
            fetched.append((record, data))
        result = import_agent_fetch(
            conn, alias=alias, account_email=email, aliases=aliases, taxonomy_path=taxonomy_path,
            fetch=lambda: f._keep_all(labels, fetched, raw_dir),
        )
        if result.n_error or result.n_refused or result.n_seen != len(missing):
            raise UnsupportedSchema("incomplete sync import")
        added = result.n_new
    _advance(conn, account, previous, dict(source=source, since=floor, through=until), ids)
    return dict(ok=True, account=alias, door="agent-fetch", start=start, through=until,
                threads=len(threads), n_seen=len(ids), n_new=added, n_existing=len(ids)-added)

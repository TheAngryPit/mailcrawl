# SPDX-License-Identifier: MIT
"""CrawlBar reads one local archive at a consistent SQLite snapshot."""

from __future__ import annotations

import json
from contextlib import closing, contextmanager
from datetime import datetime, timezone

from mailcrawl.incremental import sync_account_id
from mailcrawl.paths import UsageError, canonical_alias, data_dir, refuse_protected_path
from mailcrawl.review import open_readonly
from mailcrawl.schema import USER_VERSION
from mailcrawl.search import search_messages
from mailcrawl.store import UnsupportedSchema

STALE_AFTER = 1800
MAX_HITS = 10


@contextmanager
def _archive(home: str | None, account: str):
    alias = canonical_alias(account)
    path = data_dir(home) / f"{alias}.db"
    refuse_protected_path(path)
    with closing(open_readonly(path)) as db:
        db.execute("BEGIN")
        if db.execute("PRAGMA user_version").fetchone()[0] != USER_VERSION:
            raise UnsupportedSchema("CrawlBar needs a current archive")
        accounts = db.execute("SELECT account_id, alias FROM accounts LIMIT 2").fetchall()
        if len(accounts) != 1 or accounts[0]["alias"] != alias:
            raise UsageError("archive does not match the selected account")
        yield db, accounts[0]["account_id"]


def _utc(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace("+00:00", "Z")


def status(
    home: str | None, account: str, *, now: int, required_binding: tuple[str, str] | None = None
) -> dict:
    with _archive(home, account) as (db, account_id):
        if required_binding is not None:
            email, required_source = required_binding
            sync_account_id(db, canonical_alias(account), email)
        messages = db.execute("SELECT count(*) FROM messages WHERE account_id=?", (account_id,)).fetchone()[0]
        threads = db.execute("SELECT count(*) FROM threads WHERE account_id=?", (account_id,)).fetchone()[0]
        cursor = db.execute(
            "SELECT value, updated_at FROM cursors WHERE account_id=? AND stream='gmail-mcp-sync'",
            (account_id,),
        ).fetchone()
    doc = {
        "schema_version": "crawlkit.control.v1", "app_id": "mailcrawl", "generated_at": _utc(now),
        "state": "unknown", "summary": f"{messages:,} messages · {threads:,} conversations",
        "counts": [
            {"id": "messages", "label": "Messages", "value": messages},
            {"id": "threads", "label": "Conversations", "value": threads},
        ],
    }
    if cursor is None:
        if required_binding is not None:
            raise UsageError("complete the first sync with mailcrawl sync --since before enabling refresh")
        return doc
    try:
        saved = json.loads(cursor["value"])
        through, since, source = saved["through"], saved["since"], saved["source"]
    except (ValueError, KeyError, TypeError) as exc:
        raise UnsupportedSchema("invalid sync cursor") from exc
    if (type(through) is not int or type(since) is not int or not 0 < since < through <= now
            or through != cursor["updated_at"] or not isinstance(source, str) or not source):
        raise UnsupportedSchema("invalid sync interval")
    if required_binding is not None and source != required_source:
        raise UsageError("sync connection differs from the original connection")
    doc["last_sync_at"] = _utc(through)
    doc["state"] = "stale" if now - through > STALE_AFTER else "current"
    doc["freshness"] = {"status": doc["state"], "age_seconds": now - through, "stale_after_seconds": STALE_AFTER}
    return doc


def query(home: str | None, account: str, text: str) -> dict:
    with _archive(home, account) as (db, _):
        return {"hits": search_messages(db, text, config={}, limit=MAX_HITS)}

# SPDX-License-Identifier: MIT
"""The append-only ledger: one hash chain over what imports and forgets did."""

from __future__ import annotations

import hashlib
import json
import sqlite3

from mailcrawl.clock import as_of
from mailcrawl.schema import LEDGER_NO_UPDATE_SQL

ACTOR = "mailcrawl"


def append_ledger(
    conn: sqlite3.Connection,
    *,
    account_id: int,
    action: str,
    ref: str | None,
    detail: dict[str, object],
) -> None:
    prev = conn.execute("SELECT row_hash FROM ledger ORDER BY seq DESC LIMIT 1").fetchone()
    prev_hash = "" if prev is None else str(prev[0])
    ts = as_of(None)
    row_hash = _row_hash(prev_hash, account_id=account_id, action=action, ts=ts, ref=ref, detail=detail)
    conn.execute(
        """
        INSERT INTO ledger(ts, actor, action, account_id, ref, detail_json, prev_hash, row_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (ts, ACTOR, action, account_id, ref, _dumps(detail), prev_hash, row_hash),
    )


def erase_message_ids(conn: sqlite3.Connection, account_id: int, ids: set[str], *, apply: bool) -> int:
    rows = conn.execute(
        "SELECT seq, ts, action, account_id, ref, detail_json, row_hash FROM ledger ORDER BY seq"
    ).fetchall()
    erased = 0
    rewriting = False
    prev_hash = ""
    updates: list[tuple[str, str, str, int]] = []
    for row in rows:
        detail, count = json.loads(row["detail_json"]), 0
        if row["account_id"] == account_id:
            detail, count = _without(detail, ids)
        erased += count
        rewriting = rewriting or count > 0
        if rewriting:
            row_hash = _row_hash(
                prev_hash,
                account_id=row["account_id"],
                action=row["action"],
                ts=row["ts"],
                ref=row["ref"],
                detail=detail,
            )
            updates.append((_dumps(detail), prev_hash, row_hash, row["seq"]))
            prev_hash = row_hash
        else:
            prev_hash = str(row["row_hash"])
    if apply and updates:
        conn.execute("DROP TRIGGER ledger_no_update")
        conn.executemany("UPDATE ledger SET detail_json = ?, prev_hash = ?, row_hash = ? WHERE seq = ?", updates)
        conn.execute(LEDGER_NO_UPDATE_SQL)
    return erased


def _without(value: object, ids: set[str]) -> tuple[object, int]:
    if isinstance(value, list):
        kept = [item for item in value if not _names(item, ids)]
        erased = len(value) - len(kept)
        out = []
        for item in kept:
            inner, count = _without(item, ids)
            out.append(inner)
            erased += count
        return out, erased
    if isinstance(value, dict):
        erased = 0
        out_map = {}
        for key, item in value.items():
            out_map[key], count = _without(item, ids)
            erased += count
        return out_map, erased
    return value, 0


def _names(item: object, ids: set[str]) -> bool:
    if isinstance(item, dict):
        item = item.get("gmail_message_id")
    return isinstance(item, str) and item in ids


def _dumps(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _row_hash(
    prev_hash: str,
    *,
    account_id: int,
    action: str,
    ts: int,
    ref: str | None,
    detail: object,
) -> str:
    canonical = _dumps(
        {
            "account_id": account_id,
            "action": action,
            "actor": ACTOR,
            "detail": detail,
            "prev_hash": prev_hash,
            "ref": ref,
            "ts": ts,
        }
    )
    return hashlib.sha256((prev_hash + canonical).encode()).hexdigest()

# SPDX-License-Identifier: MIT
"""Turn a current archive into the shape an older schema version left on disk."""

import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def open_in_pairs(source: Path, work: Path, pairs: int = 12) -> tuple[list[tuple[int, int, str]], list[Path]]:
    """Copy ``source`` into ``pairs`` homes and open each one with two CLI processes started together."""
    env = {**os.environ, "http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9"}
    failures: list[tuple[int, int, str]] = []
    homes: list[Path] = []
    for pair in range(pairs):
        home = work / f"pair-{pair}"
        home.mkdir(mode=0o700)
        shutil.copy2(source, home / source.name)
        command = [sys.executable, "-m", "mailcrawl", "--json", "--home", str(home), "stats", "--account", source.stem]
        procs = [
            subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for _ in range(2)
        ]
        for proc in procs:
            out, _err = proc.communicate(timeout=60)
            if proc.returncode != 0:
                failures.append((pair, proc.returncode, out.strip()))
        homes.append(home / source.name)
    return failures, homes

_V18 = (
    "PRAGMA legacy_alter_table = ON",
    "CREATE TABLE accounts_v17 (account_id INTEGER PRIMARY KEY, alias TEXT NOT NULL UNIQUE CHECK (alias IN ('thehive','vcl','personal')), email_hash TEXT NOT NULL, gog_account_hash TEXT, created_at INTEGER NOT NULL)",
    "INSERT INTO accounts_v17 SELECT account_id, alias, email_hash, gog_account_hash, created_at FROM accounts",
    "DROP TABLE accounts",
    "ALTER TABLE accounts_v17 RENAME TO accounts",
    "PRAGMA legacy_alter_table = OFF",
)
_V17 = (
    "DROP TRIGGER IF EXISTS messages_form_insert",
    "DROP TRIGGER IF EXISTS messages_form_update",
    "ALTER TABLE messages DROP COLUMN raw_form",
)
_V16 = ("ALTER TABLE messages DROP COLUMN text_rule",)
_V15 = (
    "DROP TRIGGER IF EXISTS threads_expiry_on_insert",
    "DROP TRIGGER IF EXISTS threads_expiry_on_change",
    "DROP INDEX IF EXISTS thread_expiry",
    "ALTER TABLE threads DROP COLUMN derived_expires_at_ms",
)
_V14 = (
    "DROP TRIGGER IF EXISTS threads_change_on_insert",
    "DROP TRIGGER IF EXISTS threads_change_on_move",
    "DROP TRIGGER IF EXISTS threads_change_on_edit",
    "DROP INDEX IF EXISTS thread_change",
    "ALTER TABLE threads DROP COLUMN change_seq",
)
_V13 = (
    "DROP TRIGGER IF EXISTS messages_key_shape",
    "DROP TRIGGER IF EXISTS messages_key_fill",
    "DROP TRIGGER IF EXISTS messages_key_update",
    "DROP INDEX IF EXISTS msg_archive_key",
    "ALTER TABLE messages DROP COLUMN archive_key",
)
_V12 = (
    "DROP TRIGGER IF EXISTS messages_door_insert",
    "DROP TRIGGER IF EXISTS messages_door_update",
    "ALTER TABLE messages DROP COLUMN door",
)


def make_legacy(db: Path, version: int, gmail_ids: tuple[str, ...] = ("m1", "m2")) -> None:
    if version not in (11, 12, 13, 14, 15, 16, 17):
        raise ValueError(f"no legacy shape for user_version {version}")
    conn = sqlite3.connect(db)
    try:
        dropped = _V18 + (_V17 if version < 17 else ()) + (_V16 if version < 16 else ()) + (_V15 if version < 15 else ()) + (_V14 if version < 14 else ()) + (_V13 if version < 13 else ()) + (_V12 if version < 12 else ())
        for statement in dropped:
            conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {version}")
        conn.execute("INSERT INTO threads(account_id, gmail_thread_id) VALUES (1, 't1')")
        door = ", door" if version >= 12 else ""
        value = ", 'owner-export'" if version >= 12 else ""
        for gmail_id in gmail_ids:
            conn.execute(
                f"""
                INSERT INTO messages(
                  account_id, gmail_message_id, thread_pk, raw_sha256,
                  provenance_hash, imported_at{door}
                ) VALUES (1, ?, 1, 'raw', 'prov', 1{value})
                """,
                (gmail_id,),
            )
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()

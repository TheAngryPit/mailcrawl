# SPDX-License-Identifier: MIT
"""Open one account database and migrate it to the current schema."""

from __future__ import annotations

import hashlib
import os
import sqlite3
from pathlib import Path

from mailcrawl.clock import as_of, now_ms
from mailcrawl.paths import UsageError, canonical_alias, ensure_private_directory, refuse_protected_path
from mailcrawl.schema import ALIAS_CHECK, CHANGE_SQL, DERIVED_TABLES, DOOR_SQL, FORM_SQL, RETENTION_MS, RETENTION_SQL, FTS_SQL, JEV_SQL, KEY_SQL, SCHEMA_SQL, TEXT_RULE, TRIGRAM_SQL, USER_VERSION, V2_TABLES_SQL
from mailcrawl.takeout_repair import repair_takeout
from mailcrawl.textnorm import clean_body
from mailcrawl.threads import mark_image_only

DUMP_TABLES = (
    "accounts",
    "labels",
    "senders",
    "threads",
    "messages",
    "headers",
    "message_labels",
    "attachments",
    "cursors",
)


class UnsupportedSchema(Exception):
    pass


def migrate(conn: sqlite3.Connection) -> None:
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version == USER_VERSION:
        return
    if version == 0:
        conn.executescript(SCHEMA_SQL)
        conn.execute(f"PRAGMA user_version = {USER_VERSION}")
        conn.commit()
        return
    if version == 1:
        _migrate_v1(conn)
        version = 4
    if version == 2:
        _migrate_v2(conn)
        version = 3
    if version == 3:
        _migrate_v3(conn)
        version = 4
    if version == 4:
        _migrate_v4(conn)
        version = 5
    if version == 5:
        _migrate_v5(conn)
        version = 6
    if version == 6:
        _migrate_v6(conn)
        version = 7
    if version == 7:
        _migrate_v7(conn)
        version = 8
    if version == 8:
        _migrate_v8(conn)
        version = 9
    if version == 9:
        _migrate_v9(conn)
        version = 10
    if version == 10:
        _migrate_v10(conn)
        version = 11
    if version == 11:
        _migrate_v11(conn)
        version = 12
    if version == 12:
        _migrate_v12(conn)
        version = 13
    if version == 13:
        _migrate_v13(conn)
        version = 14
    if version == 14:
        _migrate_v14(conn)
        version = 15
    if version == 15:
        _migrate_v15(conn)
        version = 16
    if version == 16:
        _migrate_v16(conn)
        version = 17
    if version == 17:
        _migrate_v17(conn)
        return
    raise UnsupportedSchema(f"user_version {version}")


def _migrate_v1(conn: sqlite3.Connection) -> None:
    if not conn.in_transaction:
        conn.execute("BEGIN")
    columns = {row[1] for row in conn.execute("PRAGMA table_info(messages)")}
    if "body_text_raw" not in columns:
        conn.execute("ALTER TABLE messages ADD COLUMN body_text_raw TEXT")
        conn.execute("UPDATE messages SET body_text_raw = body_text")
        rows = conn.execute("SELECT msg_pk, body_text FROM messages").fetchall()
        for msg_pk, body in rows:
            conn.execute(
                "UPDATE messages SET body_text = ? WHERE msg_pk = ?",
                (clean_body(body), msg_pk),
            )
    _rebuild_fts(conn)
    _execute_statements(conn, V2_TABLES_SQL)
    conn.execute("PRAGMA user_version = 4")
    conn.commit()


def _migrate_v2(conn: sqlite3.Connection) -> None:
    if conn.in_transaction:
        conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN")
    conn.execute(
        """
        CREATE TABLE decisions_v3 (
          decision_id INTEGER PRIMARY KEY,
          thread_pk INTEGER NOT NULL REFERENCES threads,
          next_state TEXT NOT NULL CHECK (next_state IN (
            'reply','action','waiting','read_later','reference','noise','needs_review','resolved','screener'
          )),
          priority INTEGER CHECK (priority BETWEEN 0 AND 3),
          owner TEXT CHECK (owner IN ('me','other','none')),
          review_date INTEGER,
          due_date INTEGER,
          lane TEXT CHECK (lane IN ('imbox','feed','paper_trail','screened_out')),
          pinned_aside INTEGER NOT NULL DEFAULT 0,
          muted INTEGER NOT NULL DEFAULT 0,
          confidence REAL,
          source TEXT NOT NULL CHECK (source IN ('rule','embedding-cluster','llm','human','legacy-label')),
          rule_id TEXT,
          rules_version TEXT NOT NULL,
          evidence TEXT NOT NULL,
          created_at INTEGER NOT NULL,
          superseded_by INTEGER REFERENCES decisions_v3(decision_id),
          CHECK (next_state <> 'waiting' OR review_date IS NOT NULL)
        )
        """
    )
    conn.execute(
        """
        INSERT INTO decisions_v3(
          decision_id, thread_pk, next_state, priority, owner, review_date, due_date,
          lane, pinned_aside, muted, confidence, source, rule_id, rules_version,
          evidence, created_at, superseded_by
        )
        SELECT
          decision_id, thread_pk, next_state, priority, owner, review_date, due_date,
          lane, pinned_aside, muted, confidence, source, rule_id, rules_version,
          evidence, created_at, superseded_by
        FROM decisions
        """
    )
    conn.execute("DROP TABLE decisions")
    conn.execute("ALTER TABLE decisions_v3 RENAME TO decisions")
    conn.execute(
        """
        CREATE UNIQUE INDEX decisions_current
        ON decisions(thread_pk) WHERE superseded_by IS NULL
        """
    )
    conn.execute("PRAGMA user_version = 3")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")


def _migrate_v3(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(decisions)")}
    if "origin" in columns and "source_detail" in columns:
        conn.execute("PRAGMA user_version = 4")
        conn.commit()
        return
    if conn.in_transaction:
        conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("BEGIN")
    conn.execute(
        """
        CREATE TABLE decisions_v4 (
          decision_id INTEGER PRIMARY KEY,
          thread_pk INTEGER NOT NULL REFERENCES threads,
          next_state TEXT NOT NULL CHECK (next_state IN (
            'reply','action','waiting','read_later','reference','noise','needs_review','resolved','screener'
          )),
          priority INTEGER CHECK (priority BETWEEN 0 AND 3),
          owner TEXT CHECK (owner IN ('me','other','none')),
          review_date INTEGER,
          due_date INTEGER,
          lane TEXT CHECK (lane IN ('imbox','feed','paper_trail','screened_out')),
          pinned_aside INTEGER NOT NULL DEFAULT 0,
          muted INTEGER NOT NULL DEFAULT 0,
          confidence REAL,
          source TEXT NOT NULL CHECK (source IN ('rule','embedding-cluster','llm','human','legacy-label')),
          origin TEXT NOT NULL CHECK (origin IN ('rule','knn','model','human')),
          source_detail TEXT NOT NULL,
          rule_id TEXT,
          rules_version TEXT NOT NULL,
          evidence TEXT NOT NULL,
          created_at INTEGER NOT NULL,
          superseded_by INTEGER REFERENCES decisions_v4(decision_id),
          CHECK (next_state <> 'waiting' OR review_date IS NOT NULL)
        )
        """
    )
    conn.execute(
        """
        INSERT INTO decisions_v4(
          decision_id, thread_pk, next_state, priority, owner, review_date, due_date,
          lane, pinned_aside, muted, confidence, source, origin, source_detail,
          rule_id, rules_version, evidence, created_at, superseded_by
        )
        SELECT
          decision_id, thread_pk, next_state, priority, owner, review_date, due_date,
          lane, pinned_aside, muted, confidence, source,
          CASE source
            WHEN 'embedding-cluster' THEN 'knn'
            WHEN 'llm' THEN 'model'
            WHEN 'human' THEN 'human'
            WHEN 'legacy-label' THEN 'human'
            ELSE 'rule'
          END,
          COALESCE(rule_id, ''),
          rule_id, rules_version, evidence, created_at, superseded_by
        FROM decisions
        """
    )
    conn.execute("DROP TABLE decisions")
    conn.execute("ALTER TABLE decisions_v4 RENAME TO decisions")
    conn.execute(
        """
        CREATE UNIQUE INDEX decisions_current
        ON decisions(thread_pk) WHERE superseded_by IS NULL
        """
    )
    conn.execute("PRAGMA user_version = 4")
    conn.commit()
    conn.execute("PRAGMA foreign_keys = ON")


def _execute_statements(conn: sqlite3.Connection, script: str) -> None:
    pending = ""
    for line in script.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            conn.execute(pending)
            pending = ""
    if pending.strip():
        conn.execute(pending)


def _migrate_v4(conn: sqlite3.Connection) -> None:
    names = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    if "threads" in names:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(threads)")}
        if "image_only" not in columns:
            conn.execute(
                "ALTER TABLE threads ADD COLUMN image_only INTEGER NOT NULL DEFAULT 0"
            )
        mark_image_only(conn)
    if "messages" in names and "attachments" in names:
        _rebuild_fts(conn)
    else:
        if "msg_fts" not in names:
            _execute_statements(conn, FTS_SQL)
        if "msg_trigram" not in names:
            _execute_statements(conn, TRIGRAM_SQL)
    conn.execute("PRAGMA user_version = 5")
    conn.commit()


def _migrate_v5(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA user_version = 6")
    conn.commit()


def _migrate_v6(conn: sqlite3.Connection) -> None:
    _execute_statements(conn, JEV_SQL)
    conn.execute("PRAGMA user_version = 7")
    conn.commit()


def _migrate_v7(conn: sqlite3.Connection) -> None:
    names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "messages" in names:
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(messages)")}
        if "date_trusted" not in columns:
            conn.execute("ALTER TABLE messages ADD COLUMN date_trusted INTEGER NOT NULL DEFAULT 1")
    conn.execute("PRAGMA user_version = 8")
    conn.commit()


def _migrate_v8(conn: sqlite3.Connection) -> None:
    repair_takeout(conn, rewrite_unprovable=True)
    conn.execute("PRAGMA user_version = 9")
    conn.commit()


def _migrate_v9(conn: sqlite3.Connection) -> None:
    names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "threads" in names:
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(threads)")}
        if "last_msg_from_me" in columns:
            conn.execute("ALTER TABLE threads DROP COLUMN last_msg_from_me")
    if "takeout_label_override" in names:
        conn.execute("DROP TABLE takeout_label_override")
    if "cursors" in names:
        conn.execute(
            "DELETE FROM cursors WHERE stream IN ('takeout_sent', 'owner_flag')"
        )
    conn.execute("PRAGMA user_version = 10")
    conn.commit()


def _migrate_v10(conn: sqlite3.Connection) -> None:
    names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "messages" in names:
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(messages)")}
        if "from_me_origin" not in columns:
            conn.execute("ALTER TABLE messages ADD COLUMN from_me_origin TEXT")
    conn.execute("PRAGMA user_version = 11")
    conn.commit()


def _migrate_v11(conn: sqlite3.Connection) -> None:
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    if int(conn.execute("PRAGMA user_version").fetchone()[0]) != 11:
        conn.rollback()
        return
    names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "messages" in names:
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(messages)")}
        if "door" not in columns:
            conn.execute("ALTER TABLE messages ADD COLUMN door TEXT")
        conn.execute("UPDATE messages SET door = 'owner-export' WHERE door IS NULL")
        _execute_statements(conn, DOOR_SQL)
    conn.execute("PRAGMA user_version = 12")
    conn.commit()


def _migrate_v12(conn: sqlite3.Connection) -> None:
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    if int(conn.execute("PRAGMA user_version").fetchone()[0]) != 12:
        conn.rollback()
        return
    names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if {"messages", "accounts"} <= names:
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(messages)")}
        if "archive_key" not in columns:
            conn.execute("ALTER TABLE messages ADD COLUMN archive_key TEXT")
        conn.execute(
            """
            UPDATE messages
            SET archive_key = 'gmail:' || (SELECT alias FROM accounts WHERE accounts.account_id = messages.account_id)
              || '/' || gmail_message_id
            WHERE archive_key IS NULL
            """
        )
        _execute_statements(conn, KEY_SQL)
    conn.execute("PRAGMA user_version = 13")
    conn.commit()


def _migrate_v13(conn: sqlite3.Connection) -> None:
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    if int(conn.execute("PRAGMA user_version").fetchone()[0]) != 13:
        conn.rollback()
        return
    names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if {"threads", "messages"} <= names:
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(threads)")}
        if "change_seq" not in columns:
            conn.execute("ALTER TABLE threads ADD COLUMN change_seq INTEGER")
        stamped = "imported_at" in {str(row[1]) for row in conn.execute("PRAGMA table_info(messages)")}
        latest = "(SELECT max(imported_at) FROM messages WHERE messages.thread_pk = threads.thread_pk), " if stamped else ""
        ordered = conn.execute(
            f"SELECT thread_pk FROM threads WHERE change_seq IS NULL ORDER BY {latest}thread_pk"
        ).fetchall()
        start = int(conn.execute("SELECT coalesce(max(change_seq), 0) FROM threads").fetchone()[0])
        conn.executemany(
            "UPDATE threads SET change_seq = ? WHERE thread_pk = ?",
            [(start + offset, int(row[0])) for offset, row in enumerate(ordered, 1)],
        )
        _execute_statements(conn, CHANGE_SQL)
    conn.execute("PRAGMA user_version = 14")
    conn.commit()


def _migrate_v14(conn: sqlite3.Connection) -> None:
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    if int(conn.execute("PRAGMA user_version").fetchone()[0]) != 14:
        conn.rollback()
        return
    names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if {"threads", "messages"} <= names:
        columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(threads)")}
        if "derived_expires_at_ms" not in columns:
            conn.execute("ALTER TABLE threads ADD COLUMN derived_expires_at_ms INTEGER")
        if {"door", "imported_at"} <= {str(row[1]) for row in conn.execute("PRAGMA table_info(messages)")}:
            conn.execute(
                f"""
                UPDATE threads SET derived_expires_at_ms = (
                  SELECT min(imported_at) * 1000 + {RETENTION_MS} FROM messages
                  WHERE messages.thread_pk = threads.thread_pk AND messages.door = 'agent-fetch'
                )
                WHERE derived_expires_at_ms IS NULL
                """
            )
        _execute_statements(conn, RETENTION_SQL)
    conn.execute("PRAGMA user_version = 15")
    conn.commit()


def _migrate_v15(conn: sqlite3.Connection) -> None:
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    if int(conn.execute("PRAGMA user_version").fetchone()[0]) != 15:
        conn.rollback()
        return
    names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "messages" in names and "text_rule" not in {str(row[1]) for row in conn.execute("PRAGMA table_info(messages)")}:
        conn.execute("ALTER TABLE messages ADD COLUMN text_rule INTEGER")
    conn.execute("PRAGMA user_version = 16")
    conn.commit()


def _migrate_v16(conn: sqlite3.Connection) -> None:
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    if int(conn.execute("PRAGMA user_version").fetchone()[0]) != 16:
        conn.rollback()
        return
    names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "messages" in names:
        if "raw_form" not in {str(row[1]) for row in conn.execute("PRAGMA table_info(messages)")}:
            conn.execute(
                "ALTER TABLE messages ADD COLUMN raw_form TEXT NOT NULL DEFAULT 'mime' CHECK (raw_form IN ('mime','record'))"
            )
        _execute_statements(conn, FORM_SQL)
    conn.execute("PRAGMA user_version = 17")
    conn.commit()


def _migrate_v17(conn: sqlite3.Connection) -> None:
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("PRAGMA legacy_alter_table = ON")
    try:
        conn.execute("BEGIN IMMEDIATE")
        if int(conn.execute("PRAGMA user_version").fetchone()[0]) != 17:
            conn.rollback()
            return
        names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "accounts" not in names:
            conn.execute(f"PRAGMA user_version = {USER_VERSION}")
            conn.commit()
            return
        conn.execute(
            f"""
            CREATE TABLE accounts_v18 (
              account_id INTEGER PRIMARY KEY,
              alias TEXT NOT NULL UNIQUE CHECK ({ALIAS_CHECK}),
              email_hash TEXT NOT NULL,
              gog_account_hash TEXT,
              created_at INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT INTO accounts_v18(account_id, alias, email_hash, gog_account_hash, created_at) "
            "SELECT account_id, alias, email_hash, gog_account_hash, created_at FROM accounts"
        )
        conn.execute("DROP TABLE accounts")
        conn.execute("ALTER TABLE accounts_v18 RENAME TO accounts")
        conn.execute(f"PRAGMA user_version = {USER_VERSION}")
        conn.commit()
    finally:
        if conn.in_transaction:
            conn.rollback()
        conn.execute("PRAGMA legacy_alter_table = OFF")
        conn.execute("PRAGMA foreign_keys = ON")


def purge_expired(conn: sqlite3.Connection, now_ms: int) -> int:
    names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "threads" not in names:
        return 0
    expired = "SELECT thread_pk FROM threads WHERE derived_expires_at_ms <= ?"
    removed = 0
    for table in DERIVED_TABLES:
        if table not in names:
            continue
        if conn.execute(f"SELECT 1 FROM {table} WHERE thread_pk IN ({expired}) LIMIT 1", (now_ms,)).fetchone() is None:
            continue
        removed += conn.execute(f"DELETE FROM {table} WHERE thread_pk IN ({expired})", (now_ms,)).rowcount
    if removed:
        conn.commit()
    return removed


def derived_expired(conn: sqlite3.Connection, thread_pk: int, at_ms: int) -> bool:
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(threads)")}
    if "derived_expires_at_ms" not in columns:
        return False
    row = conn.execute("SELECT derived_expires_at_ms FROM threads WHERE thread_pk = ?", (thread_pk,)).fetchone()
    return row is not None and row[0] is not None and int(row[0]) <= at_ms


def index_message(
    conn: sqlite3.Connection,
    msg_pk: int,
    subject: str | None,
    body_text: str | None,
    from_hdr: str | None,
    attachment_text: str | None,
) -> None:
    values = (msg_pk, subject or "", body_text or "", from_hdr or "", attachment_text or "")
    for table in ("msg_fts", "msg_trigram"):
        conn.execute(
            f"""
            INSERT INTO {table}(rowid, subject, body_text, from_hdr, attachment_text)
            VALUES (?, ?, ?, ?, ?)
            """,
            values,
        )


def rederive_text(conn: sqlite3.Connection, msg_pk: int, body_text_raw: str | None) -> None:
    subject, stored_raw, stored_body, from_hdr, rule = conn.execute(
        "SELECT subject, body_text_raw, body_text, from_hdr, text_rule FROM messages WHERE msg_pk = ?", (msg_pk,)
    ).fetchone()
    if rule == TEXT_RULE:
        return
    if stored_raw == body_text_raw:
        conn.execute("UPDATE messages SET text_rule = ? WHERE msg_pk = ?", (TEXT_RULE, msg_pk))
        return
    attachment_text = _attachment_text(conn, msg_pk)
    for table in ("msg_fts", "msg_trigram"):
        conn.execute(
            f"""
            INSERT INTO {table}({table}, rowid, subject, body_text, from_hdr, attachment_text)
            VALUES ('delete', ?, ?, ?, ?, ?)
            """,
            (msg_pk, subject or "", stored_body or "", from_hdr or "", attachment_text),
        )
    body_text = clean_body(body_text_raw)
    conn.execute(
        "UPDATE messages SET body_text_raw = ?, body_text = ?, text_rule = ? WHERE msg_pk = ?",
        (body_text_raw, body_text, TEXT_RULE, msg_pk),
    )
    index_message(conn, msg_pk, subject, body_text, from_hdr, attachment_text)


def _attachment_text(conn: sqlite3.Connection, msg_pk: int) -> str:
    parts = conn.execute(
        """
        SELECT extracted_text FROM attachments
        WHERE msg_pk = ? AND extracted_text IS NOT NULL AND extracted_text != ''
        """,
        (msg_pk,),
    ).fetchall()
    return "\n".join(str(part[0]) for part in parts)


def _rebuild_fts(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE IF EXISTS msg_fts")
    conn.execute("DROP TABLE IF EXISTS msg_trigram")
    _execute_statements(conn, FTS_SQL)
    _execute_statements(conn, TRIGRAM_SQL)
    messages = conn.execute(
        "SELECT msg_pk, subject, body_text, from_hdr FROM messages"
    ).fetchall()
    for msg_pk, subject, body_text, from_hdr in messages:
        index_message(conn, msg_pk, subject, body_text, from_hdr, _attachment_text(conn, msg_pk))


def connect(path: Path | str) -> sqlite3.Connection:
    target = str(path)
    memory = target == ":memory:"
    if not memory:
        dest = Path(target)
        refuse_protected_path(dest)
        dest = dest.resolve()
        target = str(dest)
        ensure_private_directory(dest.parent)
        _create_private_file(dest)
    conn = sqlite3.connect(target)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # Some SQLite builds map the file by default, and mapped pages count as process RSS.
    conn.execute("PRAGMA mmap_size = 0")
    if memory:
        conn.execute("PRAGMA journal_mode = MEMORY")
    else:
        conn.execute("PRAGMA journal_mode = WAL")
    migrate(conn)
    purge_expired(conn, now_ms())
    if not memory:
        for suffix in ("", "-wal", "-shm"):
            sidecar = Path(f"{target}{suffix}")
            if sidecar.exists():
                os.chmod(sidecar, 0o600)
    return conn


def _create_private_file(path: Path) -> None:
    # SQLite gives -wal and -shm the mode of the database file, so create it private first.
    try:
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    except FileExistsError:
        os.chmod(path, 0o600)


def init_account(data: Path, alias: str, email: str) -> Path:
    canonical = canonical_alias(alias)
    ensure_private_directory(data)
    path = data / f"{canonical}.db"
    digest = hashlib.sha256(email.strip().lower().encode()).hexdigest()
    conn = connect(path)
    try:
        row = conn.execute(
            "SELECT email_hash FROM accounts WHERE alias = ?",
            (canonical,),
        ).fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO accounts(alias, email_hash, created_at)
                VALUES (?, ?, ?)
                """,
                (canonical, digest, as_of(None)),
            )
            conn.commit()
        elif row["email_hash"] != digest:
            raise UsageError("email does not match the existing account")
    finally:
        conn.close()
    return path


def ordered_row_dump(conn: sqlite3.Connection) -> str:
    lines: list[str] = []
    for table in DUMP_TABLES:
        cols = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
        order = ", ".join(cols)
        query = f"SELECT {order} FROM {table} ORDER BY {order}"
        for row in conn.execute(query):
            rendered = "\t".join("" if value is None else str(value) for value in row)
            lines.append(f"{table}|{rendered}")
    if not lines:
        return ""
    return "\n".join(lines) + "\n"


def ordered_row_dump_hash(conn: sqlite3.Connection) -> str:
    return hashlib.sha256(ordered_row_dump(conn).encode()).hexdigest()

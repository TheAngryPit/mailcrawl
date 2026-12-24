# SPDX-License-Identifier: MIT
"""Verified SQLite snapshots, migration checks and recovery into a new directory."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from itertools import zip_longest
from pathlib import Path

from mailcrawl.paths import UsageError, refuse_protected_path
from mailcrawl.schema import SCHEMA_SQL, TABLES, USER_VERSION


class UpgradeError(Exception):
    pass


def _columns(db: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


_ADDED_COLUMNS = {
    "messages": {"door": 12, "archive_key": 13, "text_rule": 16, "raw_form": 17},
    "threads": {"change_seq": 14, "derived_expires_at_ms": 15},
}


def _check(db: sqlite3.Connection) -> None:
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version >= 11:
        names = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if not names.issuperset(TABLES):
            raise UpgradeError("archive is missing required tables")
        with closing(sqlite3.connect(":memory:")) as reference:
            reference.executescript(SCHEMA_SQL)
            for table in TABLES:
                later = {field for field, first in _ADDED_COLUMNS.get(table, {}).items() if first > version}
                if not (_columns(reference, table) - later) <= _columns(db, table):
                    raise UpgradeError(f"archive is missing required columns in {table}")
    if [row[0] for row in db.execute("PRAGMA quick_check")] != ["ok"]:
        raise UpgradeError("archive integrity check failed")
    if db.execute("PRAGMA foreign_key_check").fetchone():
        raise UpgradeError("archive reference check failed")


def _account(db: sqlite3.Connection, alias: str) -> int:
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not 0 < version <= USER_VERSION:
        from mailcrawl.store import UnsupportedSchema

        raise UnsupportedSchema(f"user_version {version}")
    if [row[0] for row in db.execute("SELECT alias FROM accounts LIMIT 2")] != [alias]:
        raise UsageError("archive does not match the selected account")
    return version


def _private_folder(path: Path) -> Path:
    folder = path.parent / ".mailcrawl-backups"
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink() or not folder.is_dir() or folder.stat().st_mode & 0o077:
        raise UpgradeError("a private backup directory is required")
    return folder


def _digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _snapshot(source: sqlite3.Connection, dest: Path) -> None:
    os.close(os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    with closing(sqlite3.connect(dest)) as copy:
        source.backup(copy)
        copy.execute("PRAGMA journal_mode = DELETE")
        _check(copy)


def _backup(path: Path, alias: str, version: int) -> Path:
    folder = _private_folder(path)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        copy = Path(temp) / "snapshot"
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as reader:
            _snapshot(reader, copy)
        digest = _digest(copy)
        target = folder / f"{alias}.v{version}.{digest}.sqlite"
        try:
            os.link(copy, target)
        except FileExistsError:
            if target.is_symlink() or not target.is_file() or _digest(target) != digest:
                raise UpgradeError("existing backup does not match its checksum") from None
        return target


def _compare(old: sqlite3.Connection, new: sqlite3.Connection, version: int) -> None:
    columns = "msg_pk, account_id, gmail_message_id, thread_pk, raw_sha256"
    if version >= 12:
        columns += ", door"
    if version >= 13:
        columns += ", archive_key"
    if version >= 17:
        columns += ", raw_form"
    cursors = "SELECT * FROM cursors"
    if version < 10:
        cursors += " WHERE stream NOT IN ('takeout_sent','owner_flag','takeout_label_map')"
    for query in (
        "SELECT account_id, alias, email_hash, gog_account_hash, created_at FROM accounts ORDER BY account_id",
        "SELECT thread_pk, account_id, gmail_thread_id FROM threads ORDER BY thread_pk",
        f"SELECT {columns} FROM messages ORDER BY msg_pk",
        cursors + " ORDER BY account_id, stream",
    ):
        for left, right in zip_longest(old.execute(query), new.execute(query)):
            if left is None or right is None or tuple(left) != tuple(right):
                raise UpgradeError("migration changed archive identities or checkpoints")


@contextmanager
def protect(db: sqlite3.Connection, path: Path, version: int):
    try:
        if db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
            _account(db, path.stem)
        opened = next(row[2] for row in db.execute("PRAGMA database_list") if row[1] == "main")
        snapshot = _backup(Path(opened), path.stem, version)
        yield
        _check(db)
        with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro&immutable=1", uri=True)) as old:
            _compare(old, db, version)
    except OSError as exc:
        raise UpgradeError("could not secure the archive backup") from exc


def _archive_path(home: Path, alias: str) -> Path:
    path = home / f"{alias}.db"
    refuse_protected_path(path)
    return path.resolve()


def list_backups(home: Path, alias: str) -> list[str]:
    folder = _archive_path(home, alias).parent / ".mailcrawl-backups"
    refuse_protected_path(folder)
    if folder.is_symlink():
        raise UpgradeError("a private backup directory is required")
    if not folder.exists():
        return []
    return sorted(
        p.name for p in folder.iterdir()
        if _backup_name(alias, p.name) and not p.is_symlink() and p.is_file()
    )


def upgrade(home: Path, alias: str, *, check: bool) -> dict:
    from mailcrawl.store import migrate, secure_archive_files

    path = _archive_path(home, alias)
    if not path.is_file():
        raise UsageError("select an existing archive file")
    uri = path.as_uri() + ("?mode=ro" if check else "?mode=rw")
    with closing(sqlite3.connect(uri, uri=True)) as source:
        before = _account(source, alias)
        if check:
            with tempfile.TemporaryDirectory(prefix=f".mailcrawl-rehearsal-{alias}-", dir=path.parent) as temp:
                trial = Path(temp) / f"{alias}.db"
                _snapshot(source, trial)
                with closing(sqlite3.connect(trial)) as db:
                    db.row_factory = sqlite3.Row
                    migrate(db, archive=trial)
                    after = _account(db, alias)
        else:
            secure_archive_files(path)
            source.row_factory = sqlite3.Row
            migrate(source, archive=home / f"{alias}.db")
            if before == USER_VERSION:
                _check(source)
            after = _account(source, alias)
    return dict(ok=True, account=alias, check=check, before=before, after=after, backups=list_backups(home, alias))


def _backup_name(alias: str, backup: str):
    return re.fullmatch(rf"{re.escape(alias)}\.v([0-9]+)\.([0-9a-f]{{64}})\.sqlite", backup)


def recover(home: Path, alias: str, backup: str, output: Path) -> dict:
    match = _backup_name(alias, backup)
    if not match:
        raise UsageError("select a backup filename for this account")
    source = _archive_path(home, alias).parent / ".mailcrawl-backups" / backup
    refuse_protected_path(source)
    refuse_protected_path(output)
    if source.is_symlink() or source.parent.is_symlink() or not source.is_file():
        raise UsageError("backup is unavailable")
    try:
        output.mkdir(mode=0o700)
    except FileExistsError:
        raise UsageError("recovery needs a new output directory") from None
    target = output / f"{alias}.db"
    try:
        with tempfile.TemporaryDirectory(dir=output) as temp:
            copy = Path(temp).resolve() / "copy"
            shutil.copyfile(source, copy)
            copy.chmod(0o600)
            if _digest(copy) != match[2]:
                raise UpgradeError("backup checksum mismatch")
            with closing(sqlite3.connect(copy.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
                _check(db)
                version = _account(db, alias)
                if str(version) != match[1]:
                    raise UpgradeError("backup version mismatch")
            os.link(copy, target)
    except BaseException:
        if not any(output.iterdir()):
            output.rmdir()
        raise
    return dict(ok=True, account=alias, schema=version, database=str(target))

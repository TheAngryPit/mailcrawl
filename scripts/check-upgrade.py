#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Drive an installed MailCrawl through a legacy archive upgrade and recovery."""

import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.legacy import make_legacy


TARGET_SCHEMA = 18
MESSAGE_IDS = ("m1", "m2")


def observe(path: Path, expected: int) -> None:
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        ids = tuple(row[0] for row in db.execute("SELECT gmail_message_id FROM messages ORDER BY gmail_message_id"))
        cursors = db.execute(
            "SELECT c.account_id, a.alias, c.value, c.updated_at FROM cursors c "
            "LEFT JOIN accounts a ON a.account_id = c.account_id WHERE c.stream = 'gmail-mcp-sync'"
        ).fetchall()
    print(json.dumps(dict(database=str(path), schema=version, ids=ids, checkpoints=cursors)))
    if version != expected:
        raise SystemExit(f"Expected schema {expected}, got {version} in {path.name}")
    if ids != MESSAGE_IDS or cursors != [(1, "personal", "synthetic", 1)]:
        raise SystemExit(f"Unexpected message identities or checkpoint in {path}")


def check(executable: str, root: Path) -> None:
    home = root / "archive"
    path = home / "personal.db"
    env = {"HOME": str(root), "PATH": os.environ["PATH"]}

    def cli(command, *args):
        process = subprocess.run(
            [executable, "--home", str(home), "--json", command, "--account", "personal", *args],
            env=env, cwd=root, capture_output=True, text=True, timeout=60,
        )
        print(json.dumps(dict(argv=process.args, exit=process.returncode, stdout=process.stdout,
                              stderr=process.stderr)), flush=True)
        process.check_returncode()
        reply = json.loads(process.stdout)
        if reply.get("ok") is not True:
            raise SystemExit(f"Installed {command} did not confirm success")
        return reply

    cli("init", "--email", "sam@example.com")
    make_legacy(path, 11, MESSAGE_IDS)
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT INTO cursors VALUES (1,'gmail-mcp-sync','synthetic',1)")
        db.commit()

    def inventory():
        return {str(f.relative_to(root)): hashlib.sha256(f.read_bytes()).hexdigest()
                for f in root.rglob("*") if f.is_file()}

    original = inventory()
    trial = cli("upgrade", "--check")
    observed = inventory()
    print(json.dumps(dict(before=original, rehearsal_files=observed)))
    if (trial["before"], trial["after"], trial["check"], trial["backups"]) != (11, TARGET_SCHEMA, True, []):
        raise SystemExit("Unexpected rehearsal result")
    observed.pop("archive/personal.db-shm", None)
    if observed.get("archive/personal.db-wal") == hashlib.sha256(b"").hexdigest():
        observed.pop("archive/personal.db-wal")
    if observed != original:
        raise SystemExit("Rehearsal changed the source or left unexpected files")
    observe(path, 11)
    if cli("stats")["messages"] != len(MESSAGE_IDS):
        raise SystemExit("Unexpected message count on first open")
    observe(path, TARGET_SCHEMA)
    report = cli("upgrade")
    if (report["before"], report["after"], report["check"]) != (TARGET_SCHEMA, TARGET_SCHEMA, False):
        raise SystemExit("Explicit upgrade did not report the current schema")
    backup, = report["backups"]
    if {p.name for p in (home / ".mailcrawl-backups").iterdir()} != {backup}:
        raise SystemExit("Backup inventory disagrees with the installed CLI")
    cli("recover", "--backup", backup, "--output-dir", "recovered")
    observe(root / "recovered/personal.db", 11)
    observe(path, TARGET_SCHEMA)


if __name__ == "__main__":
    binary = shutil.which("mailcrawl")
    if not binary:
        raise SystemExit("Install MailCrawl first")
    with tempfile.TemporaryDirectory() as work:
        check(str(Path(binary).absolute()), Path(work).resolve())
    print(json.dumps(dict(verified=True, schema=TARGET_SCHEMA, recovered=11)))

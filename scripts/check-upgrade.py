#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Drive an installed MailCrawl through a legacy archive upgrade and recovery."""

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


def check(executable: str, root: Path) -> None:
    home = root / "archive"
    path = home / "personal.db"
    env = {"HOME": str(root), "PATH": os.environ["PATH"]}

    def cli(command, *args):
        process = subprocess.run(
            [executable, "--home", home, "--json", command, "--account", "personal", *args],
            env=env, cwd=root, capture_output=True, check=True, timeout=60,
        )
        return json.loads(process.stdout)

    cli("init", "--email", "sam@example.com")
    make_legacy(path, 11)
    original = path.read_bytes()
    trial = cli("upgrade", "--check")
    if trial["before"] != 11 or trial["after"] <= 11 or path.read_bytes() != original:
        raise SystemExit("Rehearsal failed or changed the source")
    cli("stats")
    report = cli("upgrade")
    if report["before"] != trial["after"] or report["after"] != trial["after"]:
        raise SystemExit("First open did not migrate the archive")
    backup, = report["backups"]
    cli("recover", "--backup", backup, "--output-dir", "recovered")
    for database, version in ((path, trial["after"]), (root / "recovered/personal.db", 11)):
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("PRAGMA user_version").fetchone()[0] != version:
                raise SystemExit("Unexpected schema after recovery")
            if db.execute("SELECT COUNT(*) FROM messages").fetchone()[0] != 2:
                raise SystemExit("Unexpected message count after recovery")
    print(f"Installed CLI upgraded schema 11 to {trial['after']} once and recovered both messages")


if __name__ == "__main__":
    binary = shutil.which("mailcrawl")
    if not binary:
        raise SystemExit("Install MailCrawl first")
    with tempfile.TemporaryDirectory() as work:
        check(str(Path(binary).absolute()), Path(work).resolve())

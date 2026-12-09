# SPDX-License-Identifier: MIT
from __future__ import annotations

import contextlib
import sqlite3
import io
import json
import tempfile
import unittest
from pathlib import Path

from mailcrawl.cli import main
from mailcrawl.schema import USER_VERSION
from mailcrawl.store import connect, init_account
from tests.legacy import make_legacy, open_in_pairs

ROOT = Path(__file__).resolve().parents[1]
EXPORT = ROOT / "testdata" / "fixtures" / "gog-export" / "native"


def run(home: Path, config: Path, *argv: str) -> tuple[int, dict]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = main(["--home", str(home), "--config", str(config), "--json", *argv])
    return code, json.loads(out.getvalue().strip().splitlines()[-1])


class AccountAliasTest(unittest.TestCase):
    def test_an_owner_chosen_alias_initializes_imports_and_reads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home, config = Path(tmp) / "archive", Path(tmp) / "config.toml"
            self.assertEqual(run(home, config, "init", "--account", "Work-2", "--email", "ada@example.com")[0], 0)
            code, result = run(home, config, "import", "gog-export", "--account", "work-2", "--dir", str(EXPORT))
            self.assertEqual((code, result["n_error"]), (0, 0))
            self.assertTrue((home / "work-2.db").is_file())
            code, listing = run(home, config, "threads", "--account", "work-2", "--changed-since", "0")
            self.assertEqual(code, 0)
            self.assertTrue(listing["threads"])
            self.assertTrue(all(row["thread_key"].startswith("gmail:work-2/") for row in listing["threads"]))

    def test_a_name_that_could_escape_the_archive_is_refused_before_anything_is_written(self) -> None:
        for name in ["../escape", "a/b", "a:b", "with space", "-leading", "", "x" * 33]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                home, config = Path(tmp) / "archive", Path(tmp) / "config.toml"
                code, result = run(home, config, "init", f"--account={name}", "--email", "ada@example.com")
                self.assertEqual((code, result["error"]), (2, "usage"))
                self.assertFalse(config.exists())
                self.assertEqual(list(Path(tmp).rglob("*.db")), [])


    def test_a_v17_archive_keeps_its_rows_and_accepts_any_safe_alias_after_opening(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            db = home / "personal.db"
            init_account(home, "personal", "ada@example.com")
            make_legacy(db, 17)
            conn = connect(db)
            try:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
                aliases = [row[0] for row in conn.execute("SELECT alias FROM accounts")]
                keys = [row[0] for row in conn.execute("SELECT archive_key FROM messages ORDER BY gmail_message_id")]
                conn.execute("INSERT INTO accounts(alias, email_hash, created_at) VALUES ('work-2', 'h', 1)")
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("INSERT INTO accounts(alias, email_hash, created_at) VALUES ('../x', 'h', 1)")
                conn.execute("INSERT INTO threads(account_id, gmail_thread_id) VALUES (2, 't2')")
                conn.execute(
                    "INSERT INTO messages(account_id, gmail_message_id, thread_pk, raw_sha256, provenance_hash, imported_at, door) "
                    "VALUES (2, 'm9', 2, 'raw', 'prov', 1, 'owner-export')"
                )
                filled = conn.execute("SELECT archive_key FROM messages WHERE gmail_message_id = 'm9'").fetchone()[0]
                self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            finally:
                conn.close()
            self.assertEqual(version, USER_VERSION)
            self.assertEqual(aliases, ["personal"])
            self.assertEqual(keys, ["gmail:personal/m1", "gmail:personal/m2"])
            self.assertEqual(filled, "gmail:work-2/m9")

    def test_two_commands_opening_a_v17_archive_together_both_succeed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            db = home / "personal.db"
            init_account(home, "personal", "ada@example.com")
            make_legacy(db, 17)
            work = home / "work"
            work.mkdir()
            failures, homes = open_in_pairs(db, work)
            self.assertEqual(failures, [])
            for path in homes:
                conn = connect(path)
                try:
                    self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], USER_VERSION)
                finally:
                    conn.close()


if __name__ == "__main__":
    unittest.main()

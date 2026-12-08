# SPDX-License-Identifier: MIT
"""Every message has one provider-neutral archive key, `provider:account/message-id` (ADR 0002)."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from mailcrawl.cli import main
from mailcrawl.schema import USER_VERSION
from mailcrawl.store import connect, init_account
from tests.legacy import make_legacy, open_in_pairs

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "testdata" / "fixtures" / "gog-export" / "native"
TAKEOUT = ROOT / "testdata" / "fixtures" / "mbox" / "takeout.mbox"


class ArchiveKeyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_imports_give_every_message_its_key_and_search_returns_it(self) -> None:
        self._json(["init", "--account", "personal", "--email", "ada@example.com"])
        self._json(["import", "gog-export", "--account", "personal", "--dir", str(NATIVE)])
        self._json(["import", "mbox", str(TAKEOUT), "--alias", "personal"])
        again = self._json(["import", "mbox", str(TAKEOUT), "--alias", "personal"])
        conn = connect(self.home / "personal.db")
        try:
            rows = conn.execute("SELECT gmail_message_id, archive_key FROM messages").fetchall()
            sample = str(conn.execute("SELECT subject FROM messages WHERE subject <> '' LIMIT 1").fetchone()[0])
        finally:
            conn.close()
        self.assertEqual(again["n_new"], 0)
        self.assertGreater(len(rows), 0)
        for gmail_id, key in rows:
            self.assertEqual(key, f"gmail:personal/{gmail_id}")
        hits = self._json(["search", sample.split()[0], "--account", "personal"])["hits"]
        self.assertGreater(len(hits), 0)
        for hit in hits:
            self.assertEqual(hit["archive_key"], f"gmail:personal/{hit['gmail_message_id']}")

    def test_v12_archive_gains_keys_in_place(self) -> None:
        db = init_account(self.home, "vcl", "ada@example.com")
        make_legacy(db, 12)
        conn = connect(db)
        try:
            keys = conn.execute("SELECT gmail_message_id, archive_key FROM messages ORDER BY 1").fetchall()
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(version, USER_VERSION)
        self.assertEqual([tuple(row) for row in keys], [("m1", "gmail:vcl/m1"), ("m2", "gmail:vcl/m2")])

    def test_empty_malformed_or_duplicate_key_is_refused(self) -> None:
        db = init_account(self.home, "vcl", "ada@example.com")
        conn = connect(db)
        try:
            conn.execute("INSERT INTO threads(account_id, gmail_thread_id) VALUES (1, 't1')")
            for gmail_id in ("m1", "m2"):
                conn.execute(
                    """
                    INSERT INTO messages(
                      account_id, gmail_message_id, thread_pk, raw_sha256,
                      provenance_hash, imported_at, door
                    ) VALUES (1, ?, 1, 'raw', 'prov', 1, 'owner-export')
                    """,
                    (gmail_id,),
                )
            for bad in (None, "", "m1", "gmail:/m1", "gmail:vcl/", "gmail:vcl/m2"):
                with self.subTest(key=bad), self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("UPDATE messages SET archive_key = ? WHERE gmail_message_id = 'm1'", (bad,))
            stored = dict(conn.execute("SELECT gmail_message_id, archive_key FROM messages").fetchall())
        finally:
            conn.close()
        self.assertEqual(stored, {"m1": "gmail:vcl/m1", "m2": "gmail:vcl/m2"})

    def test_two_commands_opening_a_v12_archive_together_both_succeed(self) -> None:
        source_home = self.home / "source"
        source_home.mkdir(mode=0o700)
        source = init_account(source_home, "personal", "ada@example.com")
        make_legacy(source, 12, gmail_ids=("m1",))
        failures, archives = open_in_pairs(source, self.home)
        for archive in archives:
            conn = connect(archive)
            try:
                keys = {row[0] for row in conn.execute("SELECT archive_key FROM messages")}
            finally:
                conn.close()
            self.assertEqual(keys, {"gmail:personal/m1"})
        self.assertEqual(failures, [])

    def _json(self, args: list[str]) -> dict[str, object]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--json", "--home", str(self.home), "--config", str(self.home / "config.toml"), *args])
        doc = json.loads(buf.getvalue())
        self.assertEqual(code, 0, doc)
        return doc


if __name__ == "__main__":
    unittest.main()

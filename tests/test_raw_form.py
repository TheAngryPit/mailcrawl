# SPDX-License-Identifier: MIT
"""Every message records whether it holds original MIME or a structured record (ADR 0003, ISC-26)."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from mailcrawl.schema import USER_VERSION
from mailcrawl.store import connect, init_account
from tests.legacy import make_legacy, open_in_pairs

INSERT = (
    "INSERT INTO messages(account_id, gmail_message_id, thread_pk, raw_sha256, provenance_hash, imported_at, door, raw_form, raw_path, raw_json)"
    " VALUES (1, ?, 1, 'raw', 'prov', 1, 'agent-fetch', ?, ?, ?)"
)


class RawFormTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.db = self.home / "personal.db"
        init_account(self.home, "personal", "ada@example.com")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _open(self) -> sqlite3.Connection:
        conn = connect(self.db)
        conn.execute("INSERT OR IGNORE INTO threads(account_id, gmail_thread_id) VALUES (1, 't1')")
        return conn

    def test_a_row_written_without_a_form_is_original_mime(self) -> None:
        conn = self._open()
        try:
            conn.execute(
                "INSERT INTO messages(account_id, gmail_message_id, thread_pk, raw_sha256, provenance_hash, imported_at, door)"
                " VALUES (1, 'm0', 1, 'raw', 'prov', 1, 'owner-export')"
            )
            self.assertEqual(conn.execute("SELECT raw_form FROM messages").fetchone()[0], "mime")
        finally:
            conn.close()

    def test_an_unknown_form_is_refused(self) -> None:
        conn = self._open()
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(INSERT, ("m1", "guess", None, None))
        finally:
            conn.close()

    def test_a_record_has_no_raw_file_and_holds_its_record(self) -> None:
        conn = self._open()
        try:
            conn.execute(INSERT, ("ok", "record", None, "{}"))
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute(INSERT, ("with-file", "record", "/x/a.eml", "{}"))
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute(INSERT, ("no-record", "record", None, None))
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute("UPDATE messages SET raw_json = NULL WHERE gmail_message_id = 'ok'")
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute("UPDATE messages SET raw_path = '/x/a.eml' WHERE gmail_message_id = 'ok'")
        finally:
            conn.close()

    def test_original_bytes_never_become_a_record_but_a_record_can_become_original(self) -> None:
        conn = self._open()
        try:
            conn.execute(INSERT, ("mime", "mime", "/x/a.eml", None))
            conn.execute(INSERT, ("rec", "record", None, "{}"))
            with self.assertRaises(sqlite3.DatabaseError):
                conn.execute("UPDATE messages SET raw_form = 'record', raw_path = NULL, raw_json = '{}' WHERE gmail_message_id = 'mime'")
            conn.execute("UPDATE messages SET raw_form = 'mime', raw_path = '/x/b.eml', raw_json = NULL WHERE gmail_message_id = 'rec'")
        finally:
            conn.close()

    def test_v16_archive_gains_the_form_in_place_with_every_row_original(self) -> None:
        make_legacy(self.db, 16)
        conn = connect(self.db)
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            forms = [row[0] for row in conn.execute("SELECT raw_form FROM messages")]
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE messages SET raw_form = 'guess'")
        finally:
            conn.close()
        self.assertEqual(version, USER_VERSION)
        self.assertEqual(forms, ["mime", "mime"])

    def test_two_commands_opening_a_v16_archive_together_both_succeed(self) -> None:
        make_legacy(self.db, 16)
        work = self.home / "work"
        work.mkdir()
        failures, homes = open_in_pairs(self.db, work)
        self.assertEqual(failures, [])
        for path in homes:
            conn = connect(path)
            try:
                self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], USER_VERSION)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()

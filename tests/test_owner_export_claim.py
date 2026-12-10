# SPDX-License-Identifier: MIT
"""Once the owner's export holds a message, agent-fetch rules no longer govern it (ADR 0001, ADR 0003, ISC-18, ISC-36, #94)."""

import io
import json
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from mailcrawl.cli import main
from mailcrawl.schema import RETENTION_MS
from mailcrawl.store import connect, purge_expired
from tests.test_export_bytes_win import _owner_gog, _owner_mbox
from tests.test_gmail_mcp import FAKE, NAMESPACE, PLAIN

DAY_MS = 86_400_000


class OwnerExportClaimTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.db = self.home / "personal.db"
        self._ok(["init", "--account", "personal", "--email", "ada@example.com"])
        with mock.patch.dict(os.environ, {"FAKE_EXECUTOR_LOG": str(self.home / "calls.jsonl")}):
            self._ok(["fetch", "--account", "personal", "--executor-account", "acc_synthetic", "--max", "5", "--executor", str(FAKE), "--executor-namespace", NAMESPACE])
        self.fetched = Path(self._row()[3])
        self.fetched_bytes = self.fetched.read_bytes()
        self.assertTrue(self.fetched.is_file())
        self.assertIsNotNone(self._stamp(), "a fetched thread carries an expiry")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_a_takeout_with_other_bytes_lifts_the_thread_expiry(self) -> None:
        mbox = self.home / "owner.mbox"
        _owner_mbox(mbox)
        self._ok(["import", "mbox", str(mbox), "--account", "personal"])
        self._assert_nothing_of_the_thread_can_expire()

    def test_a_gog_export_with_other_bytes_lifts_the_thread_expiry(self) -> None:
        self._import_gog(None)
        self._assert_nothing_of_the_thread_can_expire()

    def test_the_daily_fetch_after_a_same_bytes_gog_export_leaves_no_fetched_file(self) -> None:
        self._import_gog(self.fetched_bytes)
        self.assertFalse(self.fetched.exists())
        for _ in range(2):
            with mock.patch.dict(os.environ, {"FAKE_EXECUTOR_LOG": str(self.home / "calls.jsonl")}):
                doc = self._ok(["fetch", "--account", "personal", "--executor-account", "acc_synthetic", "--max", "5", "--executor", str(FAKE), "--executor-namespace", NAMESPACE])
            self.assertEqual(doc["n_error"], 0)
            self.assertFalse(self.fetched.exists(), "a daily fetch left the fetched file with no row naming it")

    def test_a_gog_export_with_the_same_bytes_lifts_the_thread_expiry(self) -> None:
        self._import_gog(self.fetched_bytes)
        self._assert_nothing_of_the_thread_can_expire()

    def test_a_thread_that_still_holds_another_fetched_message_keeps_the_expiry_of_that_one(self) -> None:
        arrived = int(time.time()) - 3 * 86_400
        raw = sqlite3.connect(self.db)
        try:
            thread_pk = raw.execute("SELECT thread_pk FROM messages WHERE gmail_message_id = ?", (PLAIN,)).fetchone()[0]
            raw.execute(
                "INSERT INTO messages(account_id, gmail_message_id, thread_pk, raw_sha256, provenance_hash, imported_at, door)"
                " VALUES (1, 'other-1', ?, 'raw', 'prov', ?, 'agent-fetch')",
                (thread_pk, arrived),
            )
            raw.execute("UPDATE messages SET imported_at = ? WHERE gmail_message_id = ?", (arrived - 86_400, PLAIN))
            raw.commit()
        finally:
            raw.close()
        self._import_gog(self.fetched_bytes)
        self.assertEqual(self._stamp(), arrived * 1000 + RETENTION_MS)

    def test_re_importing_a_takeout_over_a_pre_fix_row_replaces_the_fetched_bytes(self) -> None:
        self._pre_fix_state()
        mbox = self.home / "owner.mbox"
        _owner_mbox(mbox)
        self._ok(["import", "mbox", str(mbox), "--account", "personal"])
        self._assert_converged(owner_text=True)
        self.assertTrue(self._row()[3].startswith("mbox:"))
        self._assert_a_second_import_changes_nothing(["import", "mbox", str(mbox), "--account", "personal"])

    def test_re_importing_a_gog_export_over_a_pre_fix_row_replaces_the_fetched_bytes(self) -> None:
        self._pre_fix_state()
        self._import_gog(None)
        self._assert_converged(owner_text=True)
        self._assert_a_second_import_changes_nothing(["import", "gog-export", "--account", "personal", "--dir", str(self.home / "gog")])

    def test_re_importing_a_gog_export_with_the_same_bytes_repoints_the_row(self) -> None:
        self._pre_fix_state()
        self._import_gog(self.fetched_bytes)
        self._assert_converged(owner_text=False)
        self._assert_a_second_import_changes_nothing(["import", "gog-export", "--account", "personal", "--dir", str(self.home / "gog")])

    def test_a_gog_export_with_the_same_bytes_over_a_fetched_row_does_not_leave_it_naming_the_fetched_file(self) -> None:
        self._import_gog(self.fetched_bytes)
        self._assert_converged(owner_text=False)

    def _pre_fix_state(self) -> None:
        raw = sqlite3.connect(self.db)
        try:
            raw.execute("UPDATE messages SET door = 'owner-export' WHERE gmail_message_id = ?", (PLAIN,))
            raw.commit()
        finally:
            raw.close()
        door, _form, _sha, path = self._row()
        self.assertEqual((door, Path(path)), ("owner-export", self.fetched))

    def _import_gog(self, eml: bytes | None) -> None:
        root = self.home / "gog"
        _owner_gog(root, eml)
        self.assertEqual(self._ok(["import", "gog-export", "--account", "personal", "--dir", str(root)])["n_error"], 0)

    def _assert_nothing_of_the_thread_can_expire(self) -> None:
        self.assertEqual(self._row()[0], "owner-export")
        self.assertIsNone(self._stamp())
        conn = connect(self.db)
        try:
            thread_pk = conn.execute("SELECT thread_pk FROM messages WHERE gmail_message_id = ?", (PLAIN,)).fetchone()[0]
            conn.execute("INSERT INTO jev_answers VALUES (?, 'q', 'b1', 'jev-1.13.0', 'noul', '{}')", (thread_pk,))
            conn.commit()
            purge_expired(conn, int(time.time() * 1000) + 400 * DAY_MS)
            kept = conn.execute("SELECT count(*) FROM jev_answers WHERE thread_pk = ?", (thread_pk,)).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(kept, 1, "a derived row of an owner-export thread expired")

    def _assert_converged(self, *, owner_text: bool) -> None:
        door, form, sha, path = self._row()
        self.assertEqual((door, form), ("owner-export", "mime"))
        self.assertNotEqual(Path(path), self.fetched)
        self.assertFalse(Path(path).resolve().is_relative_to((self.home / "personal.raw").resolve()), "the row still names a fetched file")
        self.assertFalse(self.fetched.exists(), "the fetched raw file outlives the owner's copy")
        self.assertEqual(self._hits("walnut"), [PLAIN] if owner_text else [])
        self.assertEqual(self._hits("body-only"), [] if owner_text else [PLAIN])
        self.assertIsNone(self._stamp())
        self._ok(["forget", "--account", "personal", "--yes"])
        self.assertEqual(self._hits("walnut" if owner_text else "body-only"), [PLAIN])
        self.assertEqual(self._row()[2], sha)

    def _assert_a_second_import_changes_nothing(self, args: list[str]) -> None:
        before = self._snapshot()
        doc = self._ok(args)
        self.assertEqual((doc["n_new"], doc["n_completed"], doc["n_error"]), (0, 0, 0))
        self.assertEqual(self._snapshot(), before)

    def _snapshot(self) -> tuple:
        raw = sqlite3.connect(self.db)
        try:
            rows = raw.execute("SELECT * FROM messages ORDER BY msg_pk").fetchall()
            stamps = raw.execute("SELECT thread_pk, derived_expires_at_ms FROM threads ORDER BY thread_pk").fetchall()
        finally:
            raw.close()
        files = sorted(p.name for p in (self.home / "personal.raw").glob("*")) if (self.home / "personal.raw").exists() else []
        return (rows, stamps, files)

    def _stamp(self) -> int | None:
        raw = sqlite3.connect(self.db)
        try:
            return raw.execute(
                "SELECT threads.derived_expires_at_ms FROM threads JOIN messages USING (thread_pk) WHERE messages.gmail_message_id = ?", (PLAIN,)
            ).fetchone()[0]
        finally:
            raw.close()

    def _row(self) -> tuple:
        raw = sqlite3.connect(self.db)
        try:
            return tuple(raw.execute("SELECT door, raw_form, raw_sha256, raw_path FROM messages WHERE gmail_message_id = ?", (PLAIN,)).fetchone())
        finally:
            raw.close()

    def _hits(self, query: str) -> list[str]:
        return [hit["gmail_message_id"] for hit in self._ok(["search", "--account", "personal", query])["hits"]]

    def _ok(self, args: list[str]) -> dict:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--json", "--home", str(self.home), "--config", str(self.home / "config.toml"), *args])
        doc = json.loads(buf.getvalue())
        self.assertEqual(code, 0, doc)
        return doc


if __name__ == "__main__":
    unittest.main()

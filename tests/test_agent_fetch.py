# SPDX-License-Identifier: MIT
"""`fetch` reads recent mail through Executor and records it through the agent-fetch door (ADR 0002, ISC-13 to ISC-16)."""

import calendar
import hashlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from mailcrawl.cli import main
from mailcrawl.inference import EGRESS_EDGES
from mailcrawl.schema import RETENTION_MS

ROOT = Path(__file__).resolve().parents[1]
FAKE = ROOT / "testdata" / "executor" / "fake-executor"
READ_TOOLS = {
    "tools.google.api.gmail.users.gmailUsersMessagesList",
    "tools.google.api.gmail.users.gmailUsersMessagesGet",
    "tools.google.api.gmail.users.gmailUsersLabelsList",
}


class AgentFetchTest(unittest.TestCase):
    def setUp(self) -> None:
        before_rest_ends = mock.patch("mailcrawl.clock.time.time", return_value=calendar.timegm((2027, 1, 15, 0, 0, 0)))
        before_rest_ends.start()
        self.addCleanup(before_rest_ends.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.log = self.home / "calls.jsonl"
        self._cli(["init", "--account", "personal", "--email", "ada@example.com"])

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_fetched_messages_arrive_through_the_agent_fetch_door_with_their_bytes_kept(self) -> None:
        doc = self._fetch()
        self.assertEqual((doc["n_new"], doc["n_error"]), (2, 0))
        raw = sqlite3.connect(self.home / "personal.db")
        try:
            rows = raw.execute("SELECT door, raw_path, raw_sha256, imported_at, gmail_message_id FROM messages ORDER BY gmail_message_id").fetchall()
            stamp = raw.execute("SELECT derived_expires_at_ms FROM threads WHERE gmail_thread_id = 'a0000000000000a1'").fetchone()[0]
            labels = {row[0] for row in raw.execute("SELECT gmail_label_id FROM message_labels")}
        finally:
            raw.close()
        self.assertEqual([row[0] for row in rows], ["agent-fetch", "agent-fetch"])
        for _door, path, digest, _at, _id in rows:
            kept = Path(path)
            self.assertTrue(kept.is_file())
            self.assertEqual(hashlib.sha256(kept.read_bytes()).hexdigest(), digest)
            self.assertEqual(kept.stat().st_mode & 0o077, 0)
        self.assertEqual(stamp, min(row[3] for row in rows) * 1000 + RETENTION_MS)
        self.assertEqual(labels, {"INBOX", "UNREAD", "Label_synthetic"})

    def test_a_second_fetch_of_the_same_messages_adds_nothing(self) -> None:
        self._fetch()
        again = self._fetch()
        self.assertEqual((again["n_new"], again["n_dup"], again["n_error"]), (0, 2, 0))

    def test_an_unrecognised_executor_payload_exits_unsupported_schema_and_writes_nothing(self) -> None:
        with mock.patch.dict(os.environ, {"FAKE_EXECUTOR_MODE": "unknown"}):
            code, doc = self._run(["fetch", "--account", "personal", "--executor-account", "acc_synthetic", "--executor", str(FAKE)])
        self.assertNotEqual(code, 0)
        self.assertEqual(doc["error"], "unsupported_schema")
        raw = sqlite3.connect(self.home / "personal.db")
        try:
            self.assertEqual(raw.execute("SELECT count(*) FROM messages").fetchone()[0], 0)
        finally:
            raw.close()

    def test_an_account_that_is_not_initialized_is_refused_before_any_executor_call(self) -> None:
        with mock.patch.dict(os.environ, {"FAKE_EXECUTOR_LOG": str(self.log)}):
            code, doc = self._run(["fetch", "--account", "work", "--executor-account", "acc_synthetic", "--executor", str(FAKE)])
        self.assertEqual((code, doc["error"]), (2, "usage"))
        self.assertFalse(self.log.exists())
        self.assertFalse((self.home / "work.raw").exists())

    def test_a_bad_answer_after_good_ones_keeps_no_message_bytes(self) -> None:
        with mock.patch.dict(os.environ, {"FAKE_EXECUTOR_BREAK_ID": "a0000000000000a2"}):
            code, doc = self._run(["fetch", "--account", "personal", "--executor-account", "acc_synthetic", "--executor", str(FAKE)])
        self.assertEqual((code, doc["error"]), (3, "unsupported_schema"))
        kept = self.home / "personal.raw"
        self.assertEqual(sorted(kept.iterdir()) if kept.exists() else [], [])

    def test_fetch_calls_only_executor_read_tools(self) -> None:
        self._fetch()
        calls = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]
        self.assertGreater(len(calls), 0)
        self.assertEqual({call[1] for call in calls} - READ_TOOLS, set())
        self.assertEqual({call[0] for call in calls}, {"call"})

    def test_only_the_intake_module_reaches_executor(self) -> None:
        holders = sorted(path.name for path in (ROOT / "mailcrawl").glob("*.py") if "tools.google" in path.read_text(encoding="utf-8"))
        self.assertEqual(holders, ["agentfetch.py"])
        self.assertIn("agentfetch.py", EGRESS_EDGES["subprocess"])
        for module in ("urllib", "http", "socket", "ssl"):
            self.assertNotIn("agentfetch.py", EGRESS_EDGES[module])

    def _fetch(self) -> dict:
        with mock.patch.dict(os.environ, {"FAKE_EXECUTOR_LOG": str(self.log)}):
            code, doc = self._run(["fetch", "--account", "personal", "--executor-account", "acc_synthetic", "--max", "2", "--executor", str(FAKE)])
        self.assertEqual(code, 0, doc)
        return doc

    def _cli(self, args: list[str]) -> dict:
        code, doc = self._run(args)
        self.assertEqual(code, 0, doc)
        return doc

    def _run(self, args: list[str]) -> tuple[int, dict]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--json", "--home", str(self.home), "--config", str(self.home / "config.toml"), *args])
        return code, json.loads(buf.getvalue())


if __name__ == "__main__":
    unittest.main()

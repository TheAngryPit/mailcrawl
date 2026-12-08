# SPDX-License-Identifier: MIT
"""`mailcrawl mcp` serves search and thread read over stdio and nothing else, without writing (ISA ISC-22)."""

import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from mailcrawl.cli import main
from mailcrawl.mcp import serve

ROOT = Path(__file__).resolve().parents[1]
TAKEOUT = ROOT / "testdata" / "fixtures" / "mbox" / "takeout.mbox"


class ReadMcpTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self._cli(["--json", "init", "--account", "personal", "--email", "ada@example.com"])
        self._cli(["--json", "import", "mbox", str(TAKEOUT), "--alias", "personal"])

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_the_server_lists_exactly_search_and_thread(self) -> None:
        replies = self._session([self._request(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "0"}}), self._request(2, "tools/list", {})])
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "mailcrawl")
        self.assertEqual(sorted(tool["name"] for tool in replies[1]["result"]["tools"]), ["search", "thread"])

    def test_thread_and_search_answer_like_the_cli_and_leave_the_archive_unchanged(self) -> None:
        thread_id = self._first_thread()
        expected = [json.loads(line) for line in self._cli(["thread", "--account", "personal", "--id", thread_id]).splitlines()]
        word = expected[0]["payload"]["subject"].split()[0]
        before = self._digest()
        replies = self._session(
            [
                self._call(1, "thread", {"account": "personal", "id": thread_id}),
                self._call(2, "search", {"account": "personal", "query": word}),
            ]
        )
        self.assertEqual(self._digest(), before)
        self.assertEqual(replies[0]["result"]["structuredContent"]["rows"], expected)
        hits = replies[1]["result"]["structuredContent"]["hits"]
        self.assertGreater(len(hits), 0)
        self.assertFalse(replies[1]["result"].get("isError", False))

    def test_search_returns_at_most_k_hits(self) -> None:
        word = self._common_word()
        [many, one] = self._session([self._call(1, "search", {"account": "personal", "query": word}), self._call(2, "search", {"account": "personal", "query": word, "k": 1})])
        self.assertGreater(len(many["result"]["structuredContent"]["hits"]), 1)
        self.assertEqual(one["result"]["structuredContent"]["hits"], many["result"]["structuredContent"]["hits"][:1])

    def test_a_session_adds_only_sqlite_sidecars_and_logs_no_write(self) -> None:
        before = {path.name for path in self.home.iterdir()}
        self._session([self._call(1, "thread", {"account": "personal", "id": self._first_thread()}), self._call(2, "search", {"account": "personal", "query": self._common_word()})])
        added = {path.name for path in self.home.iterdir()} - before
        self.assertLessEqual(added, {"personal.db-wal", "personal.db-shm"})
        wal = self.home / "personal.db-wal"
        if wal.exists():
            self.assertEqual(wal.stat().st_size, 0)

    def test_a_session_leaves_a_writers_wal_unchanged(self) -> None:
        writer = sqlite3.connect(self.home / "personal.db")
        try:
            writer.execute("PRAGMA wal_autocheckpoint = 0")
            writer.execute("CREATE TABLE writer_scratch(value TEXT)")
            writer.execute("INSERT INTO writer_scratch VALUES ('kept')")
            writer.commit()
            wal = self.home / "personal.db-wal"
            before = hashlib.sha256(wal.read_bytes()).hexdigest()
            self.assertGreater(wal.stat().st_size, 0)
            self._session([self._call(1, "thread", {"account": "personal", "id": self._first_thread()}), self._call(2, "search", {"account": "personal", "query": self._common_word()})])
            self.assertEqual(hashlib.sha256(wal.read_bytes()).hexdigest(), before)
        finally:
            writer.close()

    def test_a_broken_config_is_a_tool_error_and_the_session_keeps_answering(self) -> None:
        thread_id = self._first_thread()
        (self.home / "config.toml").write_text("[accounts\n", encoding="utf-8")
        broken, alive = self._session([self._call(1, "thread", {"account": "personal", "id": thread_id}), self._request(2, "ping", {})])
        self.assertTrue(broken["result"]["isError"])
        self.assertIn("config file", broken["result"]["content"][0]["text"])
        self.assertEqual(alive["result"], {})

    def test_any_other_tool_is_refused_and_writes_nothing(self) -> None:
        before = self._digest()
        replies = self._session([self._call(1, "decide", {"account": "personal"}), self._call(2, "thread", {"account": "personal", "id": "nothing"})])
        self.assertEqual(self._digest(), before)
        self.assertEqual(replies[0]["error"]["code"], -32602)
        self.assertTrue(replies[1]["result"]["isError"])

    def _first_thread(self) -> str:
        found = json.loads(self._cli(["--json", "threads", "--account", "personal", "--changed-since", "0"]))
        return found["threads"][0]["thread_key"].split("/", 1)[1]

    def _common_word(self) -> str:
        return "example"

    def _digest(self) -> str:
        return hashlib.sha256((self.home / "personal.db").read_bytes()).hexdigest()

    def _session(self, requests: list[dict]) -> list[dict]:
        stdin = io.StringIO("".join(json.dumps(request) + "\n" for request in requests))
        stdout = io.StringIO()
        serve(stdin, stdout, home=str(self.home), config=str(self.home / "config.toml"))
        return [json.loads(line) for line in stdout.getvalue().splitlines()]

    def _call(self, ident: int, name: str, arguments: dict) -> dict:
        return self._request(ident, "tools/call", {"name": name, "arguments": arguments})

    def _request(self, ident: int, method: str, params: dict) -> dict:
        return {"jsonrpc": "2.0", "id": ident, "method": method, "params": params}

    def _cli(self, args: list[str]) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--home", str(self.home), "--config", str(self.home / "config.toml"), *args])
        self.assertEqual(code, 0, buf.getvalue())
        return buf.getvalue()


if __name__ == "__main__":
    unittest.main()

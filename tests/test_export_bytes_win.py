# SPDX-License-Identifier: MIT
"""An owner export whose bytes differ from a fetched copy replaces it, and the fetched file goes (ADR 0001, ADR 0003, #96)."""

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
from tests.test_gmail_mcp import FAKE, NAMESPACE, PLAIN, PLAIN_THREAD

OWNER_BODY = "The owner's own copy mentions the walnut desk."


def _owner_eml() -> bytes:
    lines = [
        "From: Ada Example <ada@example.com>",
        "To: Bo Example <bo@example.com>",
        "Subject: Plain hello",
        "Date: Mon, 07 Dec 2026 09:00:00 +0000",
        "Message-ID: <plain-1@example.com>",
        "MIME-Version: 1.0",
        "Content-Type: text/plain; charset=utf-8",
        "",
        OWNER_BODY,
        "",
    ]
    return "\r\n".join(lines).encode()


def _owner_mbox(path: Path) -> None:
    ident = str(int(PLAIN, 16)).encode()
    thread = str(int(PLAIN_THREAD, 16)).encode()
    head = [
        b"From " + ident + b"@xxx Mon Dec 07 09:00:00 +0000 2026",
        b"X-GM-THRID: " + thread,
        b"X-GM-MSGID: " + ident,
        b"X-Gmail-Labels: Inbox",
    ]
    path.write_bytes(b"\n".join(head) + b"\n" + _owner_eml().replace(b"\r\n", b"\n"))


def _owner_gog(root: Path, eml_bytes: bytes | None = None) -> None:
    account = root / "gmail" / "acct_synthetic"
    eml = account / "messages" / "2026" / "12" / "plain.eml"
    eml.parent.mkdir(parents=True)
    eml.write_bytes(_owner_eml() if eml_bytes is None else eml_bytes)
    (account / "labels.json").write_text(json.dumps([{"id": "INBOX", "name": "INBOX", "type": "system"}]), encoding="utf-8")
    entry = {
        "id": PLAIN,
        "threadId": PLAIN_THREAD,
        "internalDate": 1796634000000,
        "labelIds": ["INBOX"],
        "subject": "Plain hello",
        "from": "Ada Example <ada@example.com>",
        "to": ["Bo Example <bo@example.com>"],
        "date": "Mon, 07 Dec 2026 09:00:00 +0000",
        "eml": "gmail/acct_synthetic/messages/2026/12/plain.eml",
    }
    (account / "messages" / "index.jsonl").write_text(json.dumps(entry) + "\n", encoding="utf-8")


class ExportBytesWinTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self._ok(["init", "--account", "personal", "--email", "ada@example.com"])
        with mock.patch.dict(os.environ, {"FAKE_EXECUTOR_LOG": str(self.home / "calls.jsonl")}):
            self._ok(["fetch", "--account", "personal", "--executor-account", "acc_synthetic", "--max", "5", "--executor", str(FAKE), "--executor-namespace", NAMESPACE])
        self.fetched = Path(self._row()[3])
        self.assertTrue(self.fetched.is_file())
        self.assertEqual(self._hits("walnut"), [])

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_a_takeout_with_other_bytes_replaces_the_fetched_copy(self) -> None:
        mbox = self.home / "owner.mbox"
        _owner_mbox(mbox)
        doc = self._ok(["import", "mbox", str(mbox), "--account", "personal"])
        self.assertEqual(doc["n_error"], 0)
        self._assert_owner_copy_won()
        self.assertTrue(self._row()[3].startswith("mbox:"))

    def test_a_gog_export_with_other_bytes_replaces_the_fetched_copy(self) -> None:
        root = self.home / "gog"
        _owner_gog(root)
        doc = self._ok(["import", "gog-export", "--account", "personal", "--dir", str(root)])
        self.assertEqual(doc["n_error"], 0)
        self._assert_owner_copy_won()
        stored = Path(self._row()[3])
        self.assertEqual(hashlib.sha256(stored.read_bytes()).hexdigest(), self._row()[2])

    def test_forget_after_the_export_keeps_the_owner_copy(self) -> None:
        mbox = self.home / "owner.mbox"
        _owner_mbox(mbox)
        self._ok(["import", "mbox", str(mbox), "--account", "personal"])
        self._ok(["forget", "--account", "personal", "--yes"])
        self.assertEqual(self._hits("walnut"), [PLAIN])

    def test_the_next_fetch_leaves_no_fetched_file_after_a_takeout(self) -> None:
        mbox = self.home / "owner.mbox"
        _owner_mbox(mbox)
        self._ok(["import", "mbox", str(mbox), "--account", "personal"])
        doc = self._fetch()
        self.assertEqual(doc["n_error"], 0)
        self.assertFalse(self.fetched.exists(), "the next fetch wrote the fetched bytes back")
        self._ok(["forget", "--account", "personal", "--yes"])
        self.assertEqual(self._hits("walnut"), [PLAIN])

    def test_the_next_fetch_after_a_gog_export_is_not_an_error(self) -> None:
        root = self.home / "gog"
        _owner_gog(root)
        self._ok(["import", "gog-export", "--account", "personal", "--dir", str(root)])
        for _ in range(2):
            doc = self._fetch()
            self.assertEqual(doc["n_error"], 0)
            self.assertFalse(self.fetched.exists())
        self._assert_owner_copy_won()

    def test_a_refetch_through_another_spelling_of_the_home_keeps_the_file_the_row_names(self) -> None:
        alias = self.home.parent / (self.home.name + "-link")
        alias.symlink_to(self.home)
        self.addCleanup(alias.unlink)
        relative = Path(os.path.relpath(self.home, Path.cwd()))
        for home in (alias, relative):
            doc = self._fetch(home)
            self.assertEqual(doc["n_error"], 0)
            self.assertTrue(self.fetched.is_file(), f"a refetch through {home} deleted the raw file the row names")

    def test_a_refetch_from_another_folder_keeps_a_file_a_relative_home_stored(self) -> None:
        work, other = self.home / "work", self.home / "other"
        work.mkdir()
        other.mkdir()
        start = Path.cwd()
        self.addCleanup(os.chdir, start)
        os.chdir(work)
        self._ok(["init", "--account", "personal", "--email", "ada@example.com"], Path("arch"))
        self._fetch(Path("arch"))
        stored = work / Path(self._query(work / "arch", "SELECT raw_path FROM messages WHERE gmail_message_id = ?", PLAIN))
        self.assertTrue(stored.is_file())
        os.chdir(other)
        self._fetch(work / "arch")
        self.assertTrue(stored.is_file(), "a refetch from another folder deleted the file a relative home stored")

    def _query(self, home: Path, sql: str, arg: str) -> str:
        raw = sqlite3.connect(home / "personal.db")
        try:
            return str(raw.execute(sql, (arg,)).fetchone()[0])
        finally:
            raw.close()

    def _fetch(self, home: Path | None = None) -> dict:
        with mock.patch.dict(os.environ, {"FAKE_EXECUTOR_LOG": str(self.home / "calls.jsonl")}):
            return self._ok(["fetch", "--account", "personal", "--executor-account", "acc_synthetic", "--max", "5", "--executor", str(FAKE), "--executor-namespace", NAMESPACE], home)

    def _assert_owner_copy_won(self) -> None:
        door, form, _sha, path = self._row()
        self.assertEqual((door, form), ("owner-export", "mime"))
        self.assertEqual(self._hits("walnut"), [PLAIN])
        self.assertEqual(self._hits("body-only"), [])
        self.assertNotEqual(Path(path), self.fetched)
        self.assertFalse(self.fetched.exists(), "the fetched raw file outlives the owner's copy")

    def _row(self) -> tuple:
        raw = sqlite3.connect(self.home / "personal.db")
        try:
            return tuple(raw.execute("SELECT door, raw_form, raw_sha256, raw_path FROM messages WHERE gmail_message_id = ?", (PLAIN,)).fetchone())
        finally:
            raw.close()

    def _hits(self, query: str) -> list[str]:
        return [hit["gmail_message_id"] for hit in self._ok(["search", "--account", "personal", query])["hits"]]

    def _ok(self, args: list[str], home: Path | None = None) -> dict:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--json", "--home", str(home or self.home), "--config", str(self.home / "config.toml"), *args])
        doc = json.loads(buf.getvalue())
        self.assertEqual(code, 0, doc)
        return doc


if __name__ == "__main__":
    unittest.main()

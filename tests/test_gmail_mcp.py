# SPDX-License-Identifier: MIT
"""`fetch` through Google's Gmail MCP server, structured records, export completion and `forget` (ADR 0003, ISC-25 to ISC-28)."""

import base64
import calendar
import hashlib
import io
import json
import os
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from mailcrawl import agentfetch
from mailcrawl.cli import main
from mailcrawl.contract import LabelRec
from mailcrawl.schema import RECORD_SCHEMA

ROOT = Path(__file__).resolve().parents[1]
FAKE = ROOT / "testdata" / "executor" / "fake-gmail-mcp"
NAMESPACE = "tools.gmailmcp"
MCP_TOOLS = {"list_labels", "search_threads", "get_thread", "get_message"}
PLAIN, RECORD = "d0000000000000d1", "d0000000000000d2"
PLAIN_THREAD = "c0000000000000c1"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
RECORD_THREAD = "c0000000000000c2"
AFTER_REST = calendar.timegm((2027, 2, 1, 0, 0, 0))
RAW_UNSUPPORTED = (
    "RAW format is not supported for messages with attachments or non-body parts. "
    "Use PLAIN_TEXT or FULL_CONTENT format instead."
)


def _plain_takeout(path: Path) -> None:
    ident = str(int(PLAIN, 16)).encode()
    thread = str(int(PLAIN_THREAD, 16)).encode()
    lines = [
        b"From " + ident + b"@xxx Mon Dec 07 09:00:00 +0000 2026",
        b"X-GM-THRID: " + thread,
        b"X-GM-MSGID: " + ident,
        b"X-Gmail-Labels: Inbox",
        b"From: Ada Example <ada@example.com>",
        b"To: Bo Example <bo@example.com>",
        b"Subject: Plain hello",
        b"Date: Mon, 07 Dec 2026 09:00:00 +0000",
        b"Message-ID: <plain-1@example.com>",
        b"MIME-Version: 1.0",
        b"Content-Type: text/plain; charset=utf-8",
        b"",
        b"Hello from a body-only message.",
        b"",
    ]
    path.write_bytes(b"\n".join(lines))


def _takeout(path: Path) -> None:
    ident = str(int(RECORD, 16)).encode()
    thread = str(int(RECORD_THREAD, 16)).encode()
    lines = [
        b"From " + ident + b"@xxx Mon Dec 07 10:00:00 +0000 2026",
        b"X-GM-THRID: " + thread,
        b"X-GM-MSGID: " + ident,
        b"X-Gmail-Labels: Inbox",
        b"From: Example Shop <shop@example.com>",
        b"Reply-To: help@example.com",
        b"To: Ada <ada@example.com>",
        b"Subject: Your receipt",
        b"Date: Mon, 07 Dec 2026 10:00:00 +0000",
        b"Message-ID: <receipt-2@example.com>",
        b"MIME-Version: 1.0",
        b'Content-Type: multipart/mixed; boundary="b"',
        b"",
        b"--b",
        b"Content-Type: text/plain; charset=utf-8",
        b"",
        b"Thanks for your order of the green teapot.",
        b"--b",
        b'Content-Type: text/plain; name="note.txt"',
        b'Content-Disposition: attachment; filename="note.txt"',
        b"",
        b"Gift wrap requested.",
        b"--b--",
        b"",
    ]
    path.write_bytes(b"\n".join(lines))


SIBLING = "d0000000000000d3"


def _sibling_takeout(path: Path) -> None:
    ident = str(int(SIBLING, 16)).encode()
    thread = str(int(PLAIN_THREAD, 16)).encode()
    lines = [
        b"From " + ident + b"@xxx Mon Dec 07 11:00:00 +0000 2026",
        b"X-GM-THRID: " + thread,
        b"X-GM-MSGID: " + ident,
        b"X-Gmail-Labels: Inbox",
        b"From: Bo Example <bo@example.com>",
        b"To: Ada Example <ada@example.com>",
        b"Subject: Re: Plain hello",
        b"Date: Mon, 07 Dec 2026 11:00:00 +0000",
        b"Message-ID: <sibling-3@example.com>",
        b"MIME-Version: 1.0",
        b"Content-Type: text/plain; charset=utf-8",
        b"",
        b"Thanks for the hello.",
        b"",
    ]
    path.write_bytes(b"\n".join(lines))


class GmailMcpFetchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.log = self.home / "calls.jsonl"
        self._ok(["init", "--account", "personal", "--email", "ada@example.com"])

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_mcp_fetch_reaches_only_the_gmail_mcp_read_tools(self) -> None:
        self._fetch()
        paths = [json.loads(line)[1] for line in self.log.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(paths)
        for path in paths:
            self.assertNotIn("tools.google.api.gmail", path)
            prefix, tool = path.rsplit(".", 1)
            self.assertEqual(prefix, NAMESPACE)
            self.assertIn(tool, MCP_TOOLS)

    def test_a_namespace_inside_the_google_rest_app_is_refused_before_any_call(self) -> None:
        code, doc = self._fetch_with(["--executor-namespace", "tools.google.api.gmail.users"])
        self.assertEqual((code, doc["error"]), (2, "usage"))
        self.assertFalse(self.log.exists())

    def test_the_rest_route_is_refused_from_1_february_2027(self) -> None:
        with mock.patch("mailcrawl.clock.time.time", return_value=AFTER_REST):
            code, doc = self._run(["fetch", "--account", "personal", "--executor-account", "acc_synthetic", "--executor", str(FAKE)])
        self.assertEqual((code, doc["error"]), (2, "usage"))
        self.assertIn("ADR 0003", doc["detail"])
        self.assertFalse(self.log.exists())

    def test_a_body_only_message_keeps_its_bytes_and_one_google_will_not_give_raw_becomes_a_record(self) -> None:
        doc = self._fetch()
        self.assertEqual((doc["n_new"], doc["n_error"]), (2, 0))
        rows = self._rows("SELECT gmail_message_id, raw_form, raw_path, raw_sha256, raw_json, door FROM messages")
        plain, record = rows[PLAIN], rows[RECORD]
        self.assertEqual(plain[0], "mime")
        self.assertEqual(hashlib.sha256(Path(plain[1]).read_bytes()).hexdigest(), plain[2])
        self.assertEqual((record[0], record[1], record[4]), ("record", None, "agent-fetch"))
        self.assertEqual(hashlib.sha256(record[3].encode()).hexdigest(), record[2])
        stored = json.loads(record[3])
        self.assertEqual((stored["schema"], stored["id"]), (RECORD_SCHEMA, RECORD))
        self.assertEqual(len(list((self.home / "personal.raw").iterdir())), 1)
        attachments = self._query("SELECT filename, size_bytes, stored_path, extracted_text FROM attachments")
        self.assertEqual(attachments, [("receipt.pdf", None, None, None)])

    def test_raw_format_refusal_without_error_code_retries_only_the_same_message(self) -> None:
        refusal = {"isError": True, "content": [{"type": "text", "text": RAW_UNSUPPORTED}]}
        with mock.patch.dict(os.environ, {"FAKE_GMAIL_MCP_RAW_ERROR": json.dumps(refusal)}):
            doc = self._fetch()
        self.assertEqual((doc["n_new"], doc["n_error"]), (2, 0))
        self.assertEqual(self._message_requests(), [(PLAIN, "RAW"), (RECORD, "RAW"), (RECORD, "FULL_CONTENT")])
        rows = self._rows("SELECT gmail_message_id, raw_form, raw_path FROM messages")
        self.assertEqual(rows[RECORD], ("record", None))
        self.assertEqual(rows[PLAIN][0], "mime")

    def test_permission_denied_does_not_retry_even_if_metadata_mentions_raw_format(self) -> None:
        denial = {"isError": True, "content": [{"type": "text", "text": "PERMISSION_DENIED"}], "_meta": {"hint": RAW_UNSUPPORTED}}
        with mock.patch.dict(os.environ, {"FAKE_GMAIL_MCP_RAW_ERROR": json.dumps(denial)}):
            code, doc = self._fetch_with(["--executor-namespace", NAMESPACE])
        self.assertNotEqual(code, 0)
        self.assertEqual(doc["error"], "unsupported_schema")
        self.assertEqual(self._message_requests(), [(PLAIN, "RAW"), (RECORD, "RAW")])
        self.assertEqual(self._query("SELECT count(*) FROM messages"), [(0,)])

    def _message_requests(self) -> list[tuple[str, str]]:
        requests = []
        for line in self.log.read_text(encoding="utf-8").splitlines():
            _, path, _, payload = json.loads(line)
            if path == f"{NAMESPACE}.get_message":
                args = json.loads(payload)["input"]
                requests.append((args["messageId"], args["messageFormat"]))
        return requests

    def test_the_thread_reader_threads_a_record_by_thread_id_with_no_reply_id(self) -> None:
        self._fetch()
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--home", str(self.home), "--config", str(self.home / "config.toml"), "thread", "--account", "personal", "--id", RECORD_THREAD])
        self.assertEqual(code, 0)
        payload = json.loads(buf.getvalue().splitlines()[0])["payload"]
        self.assertEqual((payload["message_id"], payload["reply_to_message_id"]), (RECORD, None))
        self.assertEqual((payload["author_name"], payload["content"]), ("Example Shop", "Thanks for your order of the blue kettle."))

    def test_a_later_owner_export_replaces_the_record_with_the_original_bytes(self) -> None:
        self._fetch()
        mbox = self.home / "takeout.mbox"
        _takeout(mbox)
        doc = self._ok(["import", "mbox", str(mbox), "--account", "personal"])
        self.assertEqual((doc["n_completed"], doc["n_error"]), (1, 0))
        row = self._rows("SELECT gmail_message_id, raw_form, door, raw_path, rfc822_message_id, reply_to_hdr FROM messages")[RECORD]
        self.assertEqual(row[:2], ("mime", "owner-export"))
        self.assertTrue(row[2].startswith("mbox:"))
        self.assertEqual(row[3:], ("<receipt-2@example.com>", "help@example.com"))
        self.assertEqual(self._hits("teapot"), [RECORD])
        self.assertEqual(self._hits("kettle"), [])
        self.assertEqual(self._query("SELECT filename FROM attachments"), [("note.txt",)])

    def test_forget_counts_without_yes_and_with_yes_removes_only_agent_fetch_mail(self) -> None:
        self._fetch()
        mbox = self.home / "takeout.mbox"
        _takeout(mbox)
        self._ok(["import", "mbox", str(mbox), "--account", "personal"])
        dry = self._ok(["forget", "--account", "personal"])
        self.assertEqual((dry["applied"], dry["messages"], dry["raw_files"]), (False, 1, 1))
        self.assertEqual(len(self._query("SELECT 1 FROM messages")), 2)
        done = self._ok(["forget", "--account", "personal", "--yes"])
        self.assertEqual((done["messages"], done["threads_emptied"], done["threads_kept"]), (1, 1, 0))
        self.assertEqual(self._query("SELECT gmail_message_id, door FROM messages"), [(RECORD, "owner-export")])
        self.assertEqual(list((self.home / "personal.raw").iterdir()), [])
        self.assertEqual(self._hits("hello"), [])
        self.assertEqual(self._hits("teapot"), [RECORD])

    def test_an_export_of_a_fetched_message_keeps_it_through_forget(self) -> None:
        self._fetch()
        mbox = self.home / "plain.mbox"
        _plain_takeout(mbox)
        self._ok(["import", "mbox", str(mbox), "--account", "personal"])
        self.assertEqual(self._rows("SELECT gmail_message_id, door FROM messages")[PLAIN], ("owner-export",))
        done = self._ok(["forget", "--account", "personal", "--yes"])
        self.assertEqual(done["messages"], 1)
        self.assertEqual(self._query("SELECT gmail_message_id, door FROM messages"), [(PLAIN, "owner-export")])
        self.assertEqual(self._hits("hello"), [PLAIN])

    def test_forget_removes_the_senders_only_agent_fetched_mail_named(self) -> None:
        self._fetch()
        self.assertIn(("shop@example.com",), self._query("SELECT address_norm FROM senders"))
        self._ok(["forget", "--account", "personal", "--yes"])
        self.assertEqual(self._query("SELECT address_norm FROM senders"), [])

    def test_forget_removes_the_image_files_of_agent_fetched_attachments(self) -> None:
        self._fetch_logo("personal")
        images = [Path(row[0]) for row in self._query("SELECT stored_path FROM attachments WHERE stored_path IS NOT NULL")]
        self.assertEqual(len(images), 1)
        self.assertTrue(images[0].is_file())
        done = self._ok(["forget", "--account", "personal", "--yes"])
        self.assertEqual(done["image_files"], 1)
        self.assertFalse(images[0].exists())

    def test_forget_keeps_an_image_another_account_in_the_same_home_still_uses(self) -> None:
        self._ok(["init", "--account", "thehive", "--email", "hive@example.com"])
        self._fetch_logo("personal")
        self._fetch_logo("thehive")
        images = [Path(row[0]) for row in self._query("SELECT stored_path FROM attachments WHERE stored_path IS NOT NULL")]
        self.assertEqual(len(images), 1)
        done = self._ok(["forget", "--account", "personal", "--yes"])
        self.assertEqual(done["image_files"], 0)
        self.assertTrue(images[0].is_file())

    def test_forget_lists_a_shrunk_thread_and_leaves_no_id_of_an_emptied_one(self) -> None:
        self._fetch()
        mbox = self.home / "sibling.mbox"
        _sibling_takeout(mbox)
        self._ok(["import", "mbox", str(mbox), "--account", "personal"])
        before = self._ok(["threads", "--account", "personal", "--changed-since", "0"])
        self.assertEqual(self._counts(before), {PLAIN_THREAD: 2, RECORD_THREAD: 1})
        self.assertEqual(self._ok(["stats", "--account", "personal"])["threads"], 2)
        dump = self._archive_dump()
        for ident in (PLAIN, RECORD, PLAIN_THREAD, RECORD_THREAD, SIBLING):
            self.assertTrue(ident in dump, f"{ident} is missing before forget")
        self._ok(["forget", "--account", "personal", "--yes"])
        dump = self._archive_dump()
        for ident in (PLAIN, RECORD, RECORD_THREAD):
            self.assertFalse(ident in dump, f"{ident} is still in the archive")
        for ident in (PLAIN_THREAD, SIBLING):
            self.assertTrue(ident in dump, f"{ident} was lost")
        after = self._ok(["threads", "--account", "personal", "--changed-since", str(before["next"])])
        self.assertEqual(self._counts(after), {PLAIN_THREAD: 1})
        self.assertEqual(self._ok(["threads", "--account", "personal", "--changed-since", str(after["next"])])["threads"], [])
        self.assertEqual(self._counts(self._ok(["threads", "--account", "personal", "--changed-since", "0"])), {PLAIN_THREAD: 1})
        self.assertEqual(self._ok(["stats", "--account", "personal"])["threads"], 1)
        self.assertEqual(self._hits("kettle"), [])
        self.assertEqual(self._hits("hello"), [SIBLING])
        code, doc = self._run(["thread", "--account", "personal", "--id", RECORD_THREAD])
        self.assertEqual((code, doc["error"]), (2, "usage"))

    def test_forget_keeps_an_image_another_account_names_by_another_spelling(self) -> None:
        self._ok(["init", "--account", "thehive", "--email", "hive@example.com"])
        self._fetch_logo("personal")
        self._fetch_logo("thehive")
        image = Path(self._query("SELECT stored_path FROM attachments")[0][0])
        self._respell("thehive.db", image)
        done = self._ok(["forget", "--account", "personal", "--yes"])
        self.assertEqual(done["image_files"], 0)
        self.assertTrue(image.is_file())

    def test_forget_keeps_an_image_an_owner_export_message_names_by_another_spelling(self) -> None:
        self._fetch_logo("personal", "e0000000000000e1")
        self._fetch_logo("personal", "e0000000000000e2")
        image = Path(self._query("SELECT DISTINCT stored_path FROM attachments")[0][0])
        self._query_write("UPDATE messages SET door = 'owner-export' WHERE gmail_message_id = ?", "e0000000000000e2")
        self._respell("personal.db", image, "e0000000000000e2")
        done = self._ok(["forget", "--account", "personal", "--yes"])
        self.assertEqual((done["messages"], done["image_files"]), (1, 0))
        self.assertTrue(image.is_file())

    def test_forget_leaves_no_forgotten_message_id_in_the_ledger(self) -> None:
        forgotten, kept = "e0000000000000e1", "e0000000000000e2"
        self._fetch_logo("personal", forgotten)
        self._fetch_logo("personal", forgotten, text="other bytes")
        self._fetch_logo("personal", kept)
        self._fetch_logo("personal", kept, text="other bytes")
        self._query_write("UPDATE messages SET door = 'owner-export' WHERE gmail_message_id = ?", kept)
        self.assertEqual((self._ledger_mentions(forgotten), self._ledger_mentions(kept)), (1, 1))
        dry = self._ok(["forget", "--account", "personal"])
        self.assertEqual(self._ledger_mentions(forgotten), 1)
        done = self._ok(["forget", "--account", "personal", "--yes"])
        self.assertEqual((self._ledger_mentions(forgotten), self._ledger_mentions(kept)), (0, 1))
        self.assertEqual((dry["messages"], dry["ledger_entries"]), (1, 1))
        self.assertEqual((done["messages"], done["ledger_entries"]), (1, 1))
        rows = self._query("SELECT seq, action, ref, detail_json, prev_hash, row_hash, ts, account_id, actor FROM ledger ORDER BY seq")
        self.assertEqual([row[1] for row in rows], ["import"] * 4 + ["forget"])
        self.assertEqual(json.loads(rows[-1][3]), {"ledger_entries": 1, "messages": 1})
        self.assertEqual([json.loads(row[3])["n_error"] for row in rows[:4]], [0, 1, 0, 1])
        self._assert_chain(rows)
        raw = sqlite3.connect(self.home / "personal.db")
        try:
            for sql in ("UPDATE ledger SET actor = 'x'", "DELETE FROM ledger"):
                with self.assertRaisesRegex(sqlite3.DatabaseError, "append-only"):
                    raw.execute(sql)
        finally:
            raw.close()

    def test_forget_leaves_no_word_of_a_forgotten_message_in_any_table(self) -> None:
        forgotten, kept = "e0000000000000e1", "e0000000000000e2"
        self._fetch_logo("personal", forgotten, text="zephyrquill")
        self._fetch_logo("personal", kept, text="marigoldstem")
        self._query_write("UPDATE messages SET door = 'owner-export' WHERE gmail_message_id = ?", kept)
        self.assertEqual(self._hits("zephyrquill"), [forgotten])
        dump = self._archive_dump()
        self.assertTrue("zephyrquill" in dump and "marigoldstem" in dump)
        self.assertIn("zephyrquill", self._index_terms("msg_fts"))
        self.assertIn("yrq", self._index_terms("msg_trigram"))
        self._ok(["forget", "--account", "personal", "--yes"])
        self.assertEqual((self._hits("zephyrquill"), self._hits("marigoldstem")), ([], [kept]))
        dump = self._archive_dump()
        self.assertFalse("zephyrquill" in dump, "a word of the forgotten message is still in a table")
        self.assertTrue("marigoldstem" in dump, "the kept message lost its word")
        self.assertNotIn("zephyrquill", self._index_terms("msg_fts"))
        self.assertNotIn("yrq", self._index_terms("msg_trigram"))
        self.assertIn("marigoldstem", self._index_terms("msg_fts"))
        on_disk = b"".join(path.read_bytes() for path in self.home.glob("personal.db*") if path.is_file())
        self.assertNotIn(b"zephyrquill", on_disk)
        self.assertIn(b"marigoldstem", on_disk)

    def _index_terms(self, table: str) -> set[str]:
        raw = sqlite3.connect(self.home / "personal.db")
        try:
            raw.execute(f"CREATE VIRTUAL TABLE temp.terms USING fts5vocab(main, {table}, 'row')")
            return {row[0] for row in raw.execute("SELECT term FROM temp.terms")}
        finally:
            raw.close()

    def _archive_dump(self) -> str:
        raw = sqlite3.connect(self.home / "personal.db")
        try:
            tables = [row[0] for row in raw.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
            cells = [
                cell.decode("latin-1") if isinstance(cell, bytes) else str(cell)
                for table in tables
                for row in raw.execute(f'SELECT * FROM "{table}"')
                for cell in row
            ]
        finally:
            raw.close()
        return "\n".join(cells).lower()

    def _counts(self, listing: dict) -> dict[str, int]:
        return {row["thread_key"].split("/", 1)[1]: row["msg_count"] for row in listing["threads"]}

    def _respell(self, database: str, image: Path, message_id: str | None = None) -> None:
        link = Path(tempfile.mkdtemp()) / "home"
        self.addCleanup(shutil.rmtree, link.parent, True)
        os.symlink(self.home, link)
        spelled = link / "images" / image.name
        self.assertNotEqual(str(spelled), str(image))
        self.assertTrue(os.path.samefile(spelled, image))
        raw = sqlite3.connect(self.home / database)
        try:
            where = "" if message_id is None else f" WHERE msg_pk = (SELECT msg_pk FROM messages WHERE gmail_message_id = '{message_id}')"
            raw.execute(f"UPDATE attachments SET stored_path = ?{where}", (str(spelled),))
            raw.commit()
        finally:
            raw.close()

    def _ledger_mentions(self, message_id: str) -> int:
        return sum(message_id in " ".join(str(part) for part in row) for row in self._query("SELECT ref, detail_json FROM ledger"))

    def _assert_chain(self, rows: list[tuple]) -> None:
        previous = ""
        for seq, action, ref, detail, prev_hash, row_hash, ts, account_id, actor in rows:
            canonical = json.dumps(
                {"account_id": account_id, "action": action, "actor": actor, "detail": json.loads(detail), "prev_hash": previous, "ref": ref, "ts": ts},
                sort_keys=True,
                separators=(",", ":"),
            )
            self.assertEqual(prev_hash, previous, seq)
            self.assertEqual(row_hash, hashlib.sha256((previous + canonical).encode()).hexdigest(), seq)
            previous = row_hash

    def _fetch_logo(self, alias: str, ident: str = "e1", text: str = "see logo") -> None:
        body = (
            b"From: Bob <bob@example.com>\r\nTo: ada@example.com\r\nSubject: logo\r\nDate: Mon, 07 Dec 2026 09:00:00 +0000\r\n"
            + f"Message-ID: <logo-{ident}@example.com>\r\n".encode()
            + b"MIME-Version: 1.0\r\nContent-Type: multipart/mixed; boundary=\"b\"\r\n\r\n"
            b"--b\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n" + text.encode() + b"\r\n"
            b"--b\r\nContent-Type: image/png\r\nContent-Disposition: attachment; filename=\"logo.png\"\r\n"
            b"Content-Transfer-Encoding: base64\r\n\r\n" + base64.encodebytes(PNG) + b"--b--\r\n"
        )
        raw_dir = self.home / f"{alias}.raw"
        value = {"id": ident, "threadId": "f" + ident[1:], "internalDate": "1796634000000", "labelIds": ["INBOX"], "raw": base64.urlsafe_b64encode(body).decode()}
        executor_answer = agentfetch._keep_all((LabelRec("INBOX", "INBOX", "system"),), [agentfetch._message(value, ident, raw_dir)], raw_dir)
        with mock.patch("mailcrawl.agentfetch.fetch", return_value=executor_answer):
            self._run(["fetch", "--account", alias, "--executor-account", "acc_synthetic", "--executor", str(FAKE)])

    def test_a_refetch_after_gmail_changed_a_record_refreshes_its_labels_without_an_error(self) -> None:
        self._fetch()
        changed = self.home / "gmail-mcp"
        shutil.copytree(FAKE.parent / "gmail-mcp", changed)
        answer = changed / f"get_message-{RECORD}-FULL_CONTENT.json"
        record = json.loads(answer.read_text(encoding="utf-8"))
        record.update(labelIds=["INBOX", "Label_9"], historyId="955")
        answer.write_text(json.dumps(record), encoding="utf-8")
        labels = json.loads((changed / "list_labels.json").read_text(encoding="utf-8"))
        labels["labels"].append({"labelId": "Label_9", "name": "Archive", "labelType": "USER"})
        (changed / "list_labels.json").write_text(json.dumps(labels), encoding="utf-8")
        with mock.patch.dict(os.environ, {"FAKE_GMAIL_MCP_DIR": str(changed)}):
            doc = self._fetch()
        self.assertEqual((doc["n_new"], doc["n_dup"], doc["n_error"]), (0, 2, 0))
        stored = self._query(f"SELECT gmail_label_id FROM message_labels JOIN messages USING (msg_pk) WHERE gmail_message_id = '{RECORD}' ORDER BY 1")
        self.assertEqual(stored, [("INBOX",), ("Label_9",)])
        self.assertEqual(json.loads(self._query(f"SELECT raw_json FROM messages WHERE gmail_message_id = '{RECORD}'")[0][0])["historyId"], "955")

    def _fetch(self) -> dict:
        code, doc = self._fetch_with(["--executor-namespace", NAMESPACE])
        self.assertEqual(code, 0, doc)
        return doc

    def _fetch_with(self, extra: list[str]) -> tuple[int, dict]:
        with mock.patch.dict(os.environ, {"FAKE_EXECUTOR_LOG": str(self.log)}):
            return self._run(["fetch", "--account", "personal", "--executor-account", "acc_synthetic", "--max", "5", "--executor", str(FAKE), *extra])

    def _hits(self, query: str) -> list[str]:
        return [hit["gmail_message_id"] for hit in self._ok(["search", "--account", "personal", query])["hits"]]

    def _rows(self, sql: str) -> dict[str, tuple]:
        return {row[0]: tuple(row[1:]) for row in self._query(sql)}

    def _query_write(self, sql: str, *params: str) -> None:
        raw = sqlite3.connect(self.home / "personal.db")
        try:
            raw.execute(sql, params)
            raw.commit()
        finally:
            raw.close()

    def _query(self, sql: str) -> list[tuple]:
        raw = sqlite3.connect(self.home / "personal.db")
        try:
            return [tuple(row) for row in raw.execute(sql)]
        finally:
            raw.close()

    def _ok(self, args: list[str]) -> dict:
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

# SPDX-License-Identifier: MIT
import base64
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from mailcrawl import incremental as s
from mailcrawl.cli import main
from mailcrawl.store import UnsupportedSchema


def message(mid, date, labels=None, tid="ab"):
    return {"id": mid, "threadId": tid, "internalDate": str(date), "labelIds": labels or ["INBOX"]}


def thread(*messages):
    return {"id": "ab", "messageCount": len(messages), "messages": list(messages)}


class IncrementalTest(unittest.TestCase):
    def test_missing_is_account_scoped_and_preserves_input_order_and_duplicates(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE messages(account_id INTEGER, gmail_message_id TEXT, "
                       "UNIQUE(account_id, gmail_message_id))")
            db.executemany("INSERT INTO messages VALUES (?,?)", [(1, "aa"), (2, "bb")])
            self.assertEqual(s._missing(db, 1, []), [])
            self.assertEqual(s._missing(db, 1, iter(["bb", "aa", "cc", "bb"])),
                             ["bb", "cc", "bb"])

    def test_missing_handles_large_overlap_without_sql_variable_overflow(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE messages(account_id INTEGER, gmail_message_id TEXT, "
                       "UNIQUE(account_id, gmail_message_id))")
            ids = [f"{n:x}" for n in range(1500)]
            db.executemany("INSERT INTO messages VALUES (1,?)", [(mid,) for mid in ids[:1200]])
            queries = []
            db.set_trace_callback(queries.append)
            self.assertEqual(s._missing(db, 1, ids), ids[1200:])
            self.assertLessEqual(len(queries), 4)

    def test_advance_rechecks_messages_and_rolls_back_cursor(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE messages(account_id INTEGER, gmail_message_id TEXT, "
                       "UNIQUE(account_id, gmail_message_id))")
            db.execute("CREATE TABLE cursors(account_id INTEGER, stream TEXT, value TEXT, updated_at INTEGER, "
                       "PRIMARY KEY(account_id,stream))")
            db.execute("INSERT INTO messages VALUES(1,'aa')")
            db.commit()
            self.assertEqual(s._missing(db, 1, ["aa"]), [])
            db.execute("DELETE FROM messages WHERE gmail_message_id='aa'")
            db.commit()
            with self.assertRaises(UnsupportedSchema):
                s._advance(db, 1, None, {"through": 200}, ["aa"])
            self.assertEqual(db.execute("SELECT count(*) FROM cursors").fetchone()[0], 0)

    def test_sync_allows_large_existing_overlap_but_refuses_501_new(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE messages(account_id INTEGER, gmail_message_id TEXT, "
                       "UNIQUE(account_id, gmail_message_id))")
            db.execute("CREATE TABLE cursors(account_id INTEGER, stream TEXT, value TEXT, updated_at INTEGER, "
                       "PRIMARY KEY(account_id,stream))")
            ids = [f"{n:x}" for n in range(1200)]
            db.executemany("INSERT INTO messages VALUES (1,?)", [(mid,) for mid in ids])
            db.commit()
            calls = []
            def call(tool, params):
                calls.append(tool)
                return {}
            args = dict(alias="personal", email="ada@example.com", aliases=[], taxonomy_path=None,
                        raw_dir=None, call=call, source="synthetic", since=100, until=200)
            with patch.object(s, "sync_account_id", return_value=1), \
                 patch.object(s, "discover", return_value=["ab"]), \
                 patch.object(s, "select", return_value=ids), \
                 patch.object(s, "as_of", return_value=300):
                result = s.sync(db, **args)
                self.assertEqual((result["n_seen"], result["n_existing"], result["n_new"]), (1200, 1200, 0))
                self.assertEqual(calls, [s.f.MCP_THREAD])
                previous = s._cursor(db, 1)
                calls.clear()
                with patch.object(s, "select", return_value=ids + [f"{n:x}" for n in range(1200, 1701)]):
                    with self.assertRaisesRegex(s.UsageError, "too many new messages"):
                        s.sync(db, **{**args, "since": None, "until": 201})
                self.assertEqual(calls, [s.f.MCP_THREAD])
                self.assertEqual(s._cursor(db, 1), previous)

    def test_sync_refuses_a_message_removed_between_lookup_and_cursor_advance(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "archive.db"
            with closing(sqlite3.connect(path)) as db, closing(sqlite3.connect(path)) as other:
                db.execute("CREATE TABLE messages(account_id INTEGER, gmail_message_id TEXT, "
                           "UNIQUE(account_id, gmail_message_id))")
                db.execute("CREATE TABLE cursors(account_id INTEGER, stream TEXT, value TEXT, updated_at INTEGER, "
                           "PRIMARY KEY(account_id,stream))")
                db.execute("INSERT INTO messages VALUES(1,'aa')")
                db.commit()
                advance = s._advance
                def remove_before_advance(*args):
                    other.execute("DELETE FROM messages WHERE account_id=1 AND gmail_message_id='aa'")
                    other.commit()
                    return advance(*args)
                with patch.object(s, "sync_account_id", return_value=1), \
                     patch.object(s, "discover", return_value=["ab"]), \
                     patch.object(s, "select", return_value=["aa"]), \
                     patch.object(s, "as_of", return_value=300), \
                     patch.object(s, "_advance", side_effect=remove_before_advance):
                    with self.assertRaisesRegex(UnsupportedSchema, "archive changed during sync"):
                        s.sync(db, alias="personal", email="ada@example.com", aliases=[], taxonomy_path=None,
                               raw_dir=None, call=lambda *_: {}, source="synthetic", since=100, until=200)
                self.assertIsNone(s._cursor(db, 1))

    def test_pagination_query_and_deduplication(self):
        calls = []
        pages = iter([{"threads": [{"id": "aa"}, {"id": "bb"}], "nextPageToken": "a"},
                      {"threads": [], "nextPageToken": "b"},
                      {"nextPageToken": "c"},
                      {"threads": [{"id": "bb"}, {"id": "cc"}]}])

        def call(tool, params):
            calls.append((tool, params))
            return next(pages)

        self.assertEqual(s.discover(call, 100, 200), ["aa", "bb", "cc"])
        self.assertEqual(calls[0], ("search_threads", {"query": "after:99 before:200 -in:drafts -in:chats -in:spam -in:trash",
                                                     "pageSize": 50, "view": "THREAD_VIEW_IDS_ONLY"}))
        self.assertEqual([args["pageToken"] for _, args in calls[1:]], ["a", "b", "c"])

    def test_empty_and_malformed_search(self):
        self.assertEqual(s.discover(lambda *_: {}, 100, 200), [])
        self.assertEqual(s.discover(lambda *_: {"threads": []}, 100, 200), [])
        for final in ({}, {"threads": []}):
            pages = iter([{"threads": [{"id": "aa"}], "nextPageToken": "x"}, final])
            self.assertEqual(s.discover(lambda *_: next(pages), 100, 200), ["aa"])
        for value in (None, {"omittedContent": True}, {"unexpected": 1},
                      {"threads": None}, {"threads": [], "nextPageToken": "x", "omittedContent": True},
                      {"threads": [], "resultCountEstimate": 1},
                      {"threads": [{"id": "zz"}]}, {"threads": [{"id": "aa"}], "nextPageToken": ""}):
            with self.subTest(value=value), self.assertRaises(UnsupportedSchema):
                s.discover(lambda *_: value, 100, 200)

    def test_pagination_cycle_and_repeated_page(self):
        for pages in ([{"threads": [{"id": "aa"}], "nextPageToken": "x"},
                       {"threads": [{"id": "bb"}], "nextPageToken": "x"}],
                      [{"threads": [{"id": "aa"}], "nextPageToken": "x"},
                       {"threads": [{"id": "aa"}], "nextPageToken": "y"}],
                      [{"threads": [], "nextPageToken": "x"}, {"nextPageToken": "x"}]):
            with self.subTest(pages=pages), self.assertRaises(UnsupportedSchema):
                it = iter(pages)
                s.discover(lambda *_: next(it), 100, 200)

    def test_page_budget(self):
        with patch.object(s.f, "MAX_PAGES", 1), self.assertRaises(UnsupportedSchema):
            s.discover(lambda *_: {"threads": [{"id": "aa"}], "nextPageToken": "x"}, 100, 200)

    def test_select_interval_and_exclusions(self):
        value = thread(message("01", 99999), message("02", 100000), message("03", 199999),
                       message("04", 200000), message("05", 150000, ["DRAFT"]),
                       message("06", 150000, ["SPAM"]), message("07", 150000, ["TRASH"]),
                       message("08", 150000, ["CHAT"]))
        self.assertEqual(s.select(value, "ab", 100, 200), ["02", "03"])

    def test_incomplete_thread_fails_closed(self):
        good = message("01", 150000)
        cases = [None, {}, {"id": "ab", "messages": [good]},
                 {"id": "ab", "messages": [good], "messageCount": 2},
                 {"id": "ab", "messages": [good], "messageCount": True},
                 {"id": "ab", "messages": [good], "messageCount": 1, "omittedContent": True},
                 {"id": "ab", "messages": [good], "messageCount": 1, "nextPageToken": "x"},
                 {"id": "ab", "messages": [good], "messageCount": 1, "nextPageToken": ""},
                 thread(good, good), thread(message("01", 150000, tid="cd")),
                 thread({**good, "omittedContent": True}),
                 thread({**good, "labelIds": None}), thread({**good, "internalDate": ""}),
                 thread({**good, "internalDate": -1}), thread({**good, "internalDate": True})]
        for value in cases:
            with self.subTest(value=value), self.assertRaises(UnsupportedSchema):
                s.select(value, "ab", 100, 200)

    def test_invalid_interval(self):
        for start, end in ((0, 100), (100, 100), (200, 100), (True, 200), (1.0, 200)):
            with self.subTest(start=start, end=end), self.assertRaises(ValueError):
                s.select(thread(message("01", 150000)), "ab", start, end)
            with self.assertRaises(ValueError):
                s.discover(lambda *_: {}, start, end)


class ArchiveSyncTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.args = ["--json", "--home", tmp.name, "--config", str(self.home / "config.toml")]
        self.command("init", "--account", "personal", "--email", "ada@example.com")
        self.sync = ["sync", "--account", "personal", "--executor-account", "linked", "--executor-namespace", "tools.gmailmcp"]
        self.row = message("a1", 1700000000000)
        self.thread = thread(self.row, message("a2", 1700000000000, ["DRAFT"]))
        self.calls = []
        self.original = s.f._invoke
        mock = patch.object(s.f, "_invoke", self.invoke)
        mock.start()
        self.addCleanup(mock.stop)

    def invoke(self, executor, path, payload):
        self.assertEqual(payload["accountId"], "linked")
        tool = path.rsplit(".", 1)[-1]
        self.calls.append(tool)
        if tool == "search_threads":
            data = {"threads": [{"id": "ab"}]}
        elif tool == "get_thread":
            data = self.thread
        elif tool == "list_labels":
            data = {"labels": [{"labelId": "INBOX", "name": "Inbox"}]}
        else:
            self.assertEqual(tool, "get_message")
            self.assertEqual(payload["input"]["messageId"], "a1")
            data = dict(self.row, raw=base64.urlsafe_b64encode(
                b"From: ada@example.com\r\nSubject: kestrel\r\n\r\nArchive a kestrel.").decode())
        return {"structuredContent": data}

    def command(self, *args, status=0):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()):
            code = main(self.args + list(args))
        self.assertEqual(code, status, out.getvalue())
        return json.loads(out.getvalue())

    def test_idle_overlap_does_not_fetch_known_bodies_or_reimport(self):
        first = self.command(*self.sync, "--since", "1699999999", "--until", "1700000010")
        self.assertEqual((first["n_new"], first["through"]), (1, 1700000010))
        self.calls.clear()
        second = self.command(*self.sync, "--until", "1700000020")
        self.assertEqual((second["n_new"], second["through"]), (0, 1700000020))
        self.assertEqual(self.calls, ["search_threads", "get_thread"])
        self.assertEqual(len(self.command("search", "--account", "personal", "kestrel")["hits"]), 1)
        self.assertEqual(len(list((self.home / "personal.raw").glob("*.eml"))), 1)
        with closing(sqlite3.connect(self.home / "personal.db")) as db:
            self.assertEqual(db.execute("SELECT seen_at FROM labels WHERE gmail_label_id='INBOX'").fetchone()[0], 1700000000)
            self.assertEqual(db.execute("SELECT msg_count FROM senders").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT msg_count FROM threads").fetchone()[0], 1)

    def test_missing_checkpoint_and_wrong_connection_never_call_executor(self):
        self.command(*self.sync, status=2)
        self.assertEqual(self.calls, [])
        self.command(*self.sync, "--since", "1699999999", "--until", "1700000010")
        self.calls.clear()
        self.command(*self.sync, "--executor-account", "another", status=2)
        self.command(*self.sync, "--since", "1700000030", status=2)
        self.assertEqual(self.calls, [])

    def test_incomplete_thread_preserves_watermark(self):
        self.command(*self.sync, "--since", "1699999900", "--until", "1699999999")
        self.thread["messageCount"] = 3
        self.command(*self.sync, "--until", "1700000010", status=3)
        self.thread["messageCount"] = 2
        retry = self.command(*self.sync, "--until", "1700000010")
        self.assertEqual((retry["n_new"], retry["through"]), (1, 1700000010))

    def test_failed_receipt_replays_from_durable_rows(self):
        with patch.object(s, "_advance", side_effect=sqlite3.OperationalError):
            self.command(*self.sync, "--since", "1699999999", "--until", "1700000010", status=1)
        self.calls.clear()
        result = self.command(*self.sync, "--since", "1699999999", "--until", "1700000010")
        self.assertEqual((result["n_new"], result["through"]), (0, 1700000010))
        self.assertNotIn("get_message", self.calls)

    def test_empty_success_is_distinct_from_an_unavailable_response(self):
        with patch.object(s.f, "_invoke", return_value={"structuredContent": {}}):
            out = self.command(*self.sync, "--since", "1699999999", "--until", "1700000010")
        self.assertEqual(out["through"], 1700000010)
        for malformed in ({}, {"isError": True}, {"structuredContent": {"omittedContent": True}}):
            with patch.object(s.f, "_invoke", return_value=malformed):
                self.command(*self.sync, "--until", "1700000030", status=3)
        self.assertEqual(self.command(*self.sync, "--until", "1700000020")["n_new"], 1)

    def test_forget_resets_only_on_confirmation(self):
        self.command(*self.sync, "--since", "1699999999", "--until", "1700000010")
        self.command("forget", "--account", "personal")
        self.command(*self.sync, "--until", "1700000020")
        self.command("forget", "--account", "personal", "--yes")
        self.calls.clear()
        self.command(*self.sync, status=2)
        self.assertEqual(self.calls, [])

    def test_changed_message_and_mismatched_account_never_advance(self):
        def changed(executor, path, payload):
            result = self.invoke(executor, path, payload)
            if path.endswith(".get_message"):
                result["structuredContent"]["labelIds"] = ["DRAFT"]
            return result
        with patch.object(s.f, "_invoke", changed):
            self.command(*self.sync, "--since", "1699999999", "--until", "1700000010", status=3)
        self.assertFalse((self.home / "personal.raw").exists())
        self.calls.clear()
        cfg = self.home / "config.toml"
        cfg.write_text(cfg.read_text().replace("ada@example.com", "different@example.com"))
        self.command(*self.sync, "--since", "1699999999", "--until", "1700000010", status=2)
        self.assertEqual(self.calls, [])

    def test_real_cli_envelope_and_fallback(self):
        executor = Path(__file__).resolve().parents[1] / "testdata" / "executor" / "fake-gmail-mcp"
        with patch.object(s.f, "_invoke", self.original):
            out = self.command(*self.sync, "--executor", str(executor), "--since", "1796633999", "--until", "1796637601")
        self.assertEqual(out["n_new"], 2)
        with closing(sqlite3.connect(self.home / "personal.db")) as db:
            self.assertEqual(dict(db.execute("SELECT raw_form, count(*) FROM messages GROUP BY raw_form")), {"mime": 1, "record": 1})
            self.assertEqual(db.execute("SELECT count(*) FROM messages WHERE door='agent-fetch'").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()

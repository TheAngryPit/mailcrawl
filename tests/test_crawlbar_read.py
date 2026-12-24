# SPDX-License-Identifier: MIT
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path

from mailcrawl.cli import main
from mailcrawl.crawlbar_read import query, status
from mailcrawl.paths import UsageError
from mailcrawl.store import UnsupportedSchema

TAKEOUT = Path(__file__).resolve().parents[1] / "testdata" / "fixtures" / "mbox" / "takeout.mbox"


class CrawlBarReadTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.db = Path(self.home) / "sample.db"
        args = ["--json", "--home", self.home, "--config", str(self.db.with_suffix(".toml"))]
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main([*args, "init", "--account", "sample", "--email", "ada@example.com"]), 0)
            self.assertEqual(main([*args, "import", "mbox", str(TAKEOUT), "--account", "sample"]), 0)

    def test_import_only_has_counts_without_claiming_sync_and_keyword_read_has_no_writes(self):
        before = self.db.read_bytes()
        doc = status(self.home, "sample", now=3600)
        self.assertEqual(doc["state"], "unknown")
        self.assertNotIn("last_sync_at", doc)
        self.assertEqual({c["id"]: c["value"] for c in doc["counts"]}, {"messages": 5, "threads": 3})
        self.assertNotIn("example.com", json.dumps(doc))
        self.assertNotIn("18867251edfa0001", json.dumps(doc))
        self.assertEqual(query(self.home, "sample", "mboxtoken")["hits"][0]["gmail_message_id"], "18867251edfa0001")
        self.assertEqual(query(self.home, "sample", "missingtoken")["hits"], [])
        self.assertEqual(before, self.db.read_bytes())

    def test_freshness_uses_only_the_confirmed_sync_cursor(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("INSERT INTO cursors SELECT account_id,'another','{}',5000 FROM accounts")
            db.execute("INSERT INTO cursors SELECT account_id,'gmail-mcp-sync',?,3600 FROM accounts",
                       (json.dumps({"through": 3600, "source": "opaque", "since": 1}),))
        current = status(self.home, "sample", now=5400)
        self.assertEqual(current["state"], "current")
        self.assertEqual(current["last_sync_at"], "1970-01-01T01:00:00Z")
        self.assertNotIn("opaque", json.dumps(current))
        self.assertEqual(status(self.home, "sample", now=5401)["state"], "stale")
        with self.assertRaises(UnsupportedSchema):
            status(self.home, "sample", now=3500)

    def test_missing_mismatched_and_outdated_archives_are_never_created_or_migrated(self):
        with self.assertRaises(UsageError):
            status(self.home, "other", now=3600)
        other = self.db.with_name("other.db")
        self.assertFalse(other.exists())
        other.write_bytes(self.db.read_bytes())
        with self.assertRaises(UsageError):
            query(self.home, "other", "mboxtoken")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("PRAGMA user_version=1")
        before = self.db.read_bytes()
        with self.assertRaises(UnsupportedSchema):
            status(self.home, "sample", now=3600)
        with self.assertRaises(UnsupportedSchema):
            query(self.home, "sample", "mboxtoken")
        self.assertEqual(before, self.db.read_bytes())

    def test_keyword_results_are_bounded(self):
        first = TAKEOUT.read_bytes().split(b"\nFrom ", 1)[0]
        batch = self.db.with_suffix(".mbox")
        batch.write_bytes(b"\n".join(
            first.replace(b"1767225600000000001", str(1767225600000000100 + i).encode())
            for i in range(12)
        ))
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--json", "--home", self.home, "--config", str(self.db.with_suffix(".toml")),
                                   "import", "mbox", str(batch), "--account", "sample"]), 0)
        self.assertEqual(len(query(self.home, "sample", "mboxtoken")["hits"]), 10)

    def test_missing_archive_is_not_created(self):
        with self.assertRaises(UsageError):
            status(self.home, "missing", now=3600)
        self.assertFalse(self.db.with_name("missing.db").exists())

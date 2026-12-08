# SPDX-License-Identifier: MIT
"""`threads --changed-since` lists threads the archive changed after a cursor, oldest change first (ISA ISC-21)."""

import io
import json
import shutil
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
GOG_AFTER = ROOT / "testdata" / "fixtures" / "mbox" / "gog-after"


class ChangedSinceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_listing_follows_imports_oldest_change_first(self) -> None:
        self._json(["init", "--account", "personal", "--email", "ada@example.com"])
        self._json(["import", "mbox", str(TAKEOUT), "--alias", "personal"])
        first = self._threads(0)
        keys = [row["thread_key"] for row in first["threads"]]
        self.assertGreater(len(keys), 0)
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len(keys), self._count("SELECT count(*) FROM threads WHERE msg_count > 0"))
        changes = [row["change"] for row in first["threads"]]
        self.assertEqual(changes, sorted(changes))
        self.assertEqual(first["next"], changes[-1])
        for row in first["threads"]:
            self.assertRegex(row["thread_key"], r"^gmail:personal/.+")
        self.assertEqual(self._threads(first["next"])["threads"], [])

        self._json(["import", "mbox", str(TAKEOUT), "--alias", "personal"])
        self.assertEqual(self._threads(first["next"])["threads"], [])

        self._json(["import", "gog-export", "--account", "personal", "--dir", str(NATIVE)])
        later = self._threads(first["next"])
        touched = [row["thread_key"] for row in later["threads"]]
        self.assertGreater(len(touched), 0)
        self.assertEqual([row["change"] for row in later["threads"]], sorted(row["change"] for row in later["threads"]))
        self.assertTrue(all(row["change"] > first["next"] for row in later["threads"]))
        everything = self._threads(0)
        self.assertEqual([row["thread_key"] for row in everything["threads"]][-len(touched):], touched)

    def test_a_reimport_that_corrects_a_date_is_a_change(self) -> None:
        self._json(["init", "--account", "personal", "--email", "ada@example.com"])
        self._json(["import", "mbox", str(TAKEOUT), "--alias", "personal"])
        cursor = self._threads(0)["next"]
        copy = self.home / "gog-copy"
        shutil.copytree(GOG_AFTER, copy)
        index = next(copy.rglob("index.jsonl"))
        record = json.loads(index.read_text(encoding="utf-8").splitlines()[0])
        record["internalDate"] = int(record["internalDate"]) + 3_600_000
        index.write_text(json.dumps(record) + "\n", encoding="utf-8")
        self._json(["import", "gog-export", "--account", "personal", "--dir", str(copy)])
        changed = self._threads(cursor)["threads"]
        self.assertEqual(len(changed), 1)
        self.assertGreater(changed[0]["change"], cursor)
        shutil.rmtree(copy)
        shutil.copytree(GOG_AFTER, copy)
        index = next(copy.rglob("index.jsonl"))
        index.write_text(json.dumps(record) + "\n", encoding="utf-8")
        again = self._threads(changed[0]["change"])
        self._json(["import", "gog-export", "--account", "personal", "--dir", str(copy)])
        self.assertEqual(self._threads(again["next"])["threads"], [])

    def test_paging_with_a_limit_sees_every_thread_once(self) -> None:
        self._json(["init", "--account", "personal", "--email", "ada@example.com"])
        self._json(["import", "mbox", str(TAKEOUT), "--alias", "personal"])
        self._json(["import", "gog-export", "--account", "personal", "--dir", str(NATIVE)])
        whole = [row["thread_key"] for row in self._threads(0)["threads"]]
        paged: list[str] = []
        cursor = 0
        while True:
            page = self._threads(cursor, limit=1)
            if not page["threads"]:
                self.assertEqual(page["next"], cursor)
                break
            self.assertEqual(len(page["threads"]), 1)
            paged.extend(row["thread_key"] for row in page["threads"])
            cursor = page["next"]
        self.assertEqual(paged, whole)

    def test_a_bad_cursor_or_limit_is_refused(self) -> None:
        self._json(["init", "--account", "personal", "--email", "ada@example.com"])
        for extra in (["--changed-since", "-1"], ["--changed-since", "0", "--limit", "0"]):
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = main(["--json", "--home", str(self.home), "--config", str(self.home / "config.toml"), "threads", "--account", "personal", *extra])
            self.assertNotEqual(code, 0)
            self.assertEqual(json.loads(buf.getvalue())["error"], "usage")

    def test_v13_archive_gains_change_numbers_in_place(self) -> None:
        db = init_account(self.home, "vcl", "ada@example.com")
        make_legacy(db, 13)
        listed = self._threads(0, account="vcl")
        conn = connect(db)
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(version, USER_VERSION)
        self.assertEqual([row["thread_key"] for row in listed["threads"]], ["gmail:vcl/t1"])
        self.assertEqual(listed["threads"][0]["change"], 1)

    def test_two_commands_opening_a_v13_archive_together_both_succeed(self) -> None:
        db = init_account(self.home, "vcl", "ada@example.com")
        make_legacy(db, 13)
        work = self.home / "work"
        work.mkdir()
        failures, homes = open_in_pairs(db, work)
        self.assertEqual(failures, [])
        for path in homes:
            conn = connect(path)
            try:
                seq = conn.execute("SELECT change_seq FROM threads").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(seq, 1)

    def _threads(self, cursor: int, limit: int | None = None, account: str = "personal") -> dict:
        extra = [] if limit is None else ["--limit", str(limit)]
        return self._json(["threads", "--account", account, "--changed-since", str(cursor), *extra])

    def _count(self, sql: str) -> int:
        conn = connect(self.home / "personal.db")
        try:
            return int(conn.execute(sql).fetchone()[0])
        finally:
            conn.close()

    def _json(self, args: list[str]) -> dict:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--json", "--home", str(self.home), "--config", str(self.home / "config.toml"), *args])
        doc = json.loads(buf.getvalue())
        self.assertEqual(code, 0, doc)
        return doc


if __name__ == "__main__":
    unittest.main()

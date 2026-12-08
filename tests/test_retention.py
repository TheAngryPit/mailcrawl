# SPDX-License-Identifier: MIT
"""Derived rows from agent-fetch messages expire 30 days after arrival; owner-export rows never do (ADR 0001, ISC-17 to ISC-19)."""

import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from mailcrawl.cli import main
from mailcrawl.jev import FakeJev, jev_decide
from mailcrawl.schema import RETENTION_MS, USER_VERSION
from mailcrawl.search import search_messages
from mailcrawl.store import connect, index_message, init_account
from tests.legacy import make_legacy, open_in_pairs

DAY = 86_400


class RetentionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.db = init_account(self.home, "personal", "ada@example.com")
        self.now = int(time.time())

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_agent_fetch_thread_carries_an_expiry_in_ms_from_arrival(self) -> None:
        arrived = self.now - DAY
        self._thread("recent", "agent-fetch", arrived)
        self._thread("owned", "owner-export", self.now - 400 * DAY)
        conn = connect(self.db)
        try:
            stamps = dict(conn.execute("SELECT gmail_thread_id, derived_expires_at_ms FROM threads").fetchall())
        finally:
            conn.close()
        self.assertEqual(RETENTION_MS, 30 * DAY * 1000)
        self.assertEqual(stamps["recent"], arrived * 1000 + RETENTION_MS)
        self.assertIsNone(stamps["owned"])

    def test_expired_agent_fetch_rows_are_gone_on_the_next_open(self) -> None:
        self._thread("stale", "agent-fetch", self.now - 31 * DAY)
        self._thread("fresh", "agent-fetch", self.now - 29 * DAY)
        self._thread("owned", "owner-export", self.now - 400 * DAY)
        self._mixed("mixed", self.now - 31 * DAY)
        conn = connect(self.db)
        try:
            answers = self._derived(conn, "jev_answers")
            reranks = self._derived(conn, "jev_rerank")
        finally:
            conn.close()
        self.assertEqual(answers, {"fresh", "owned"})
        self.assertEqual(reranks, {"fresh", "owned"})

    def test_v14_archive_gains_expiry_in_place(self) -> None:
        make_legacy(self.db, 14)
        raw = sqlite3.connect(self.db)
        try:
            raw.execute("UPDATE messages SET door = 'agent-fetch', imported_at = ? WHERE gmail_message_id = 'm1'", (self.now - 31 * DAY,))
            raw.execute("INSERT INTO jev_answers VALUES (1, 'q', 'b1', 'jev-1.13.0', 'noul', '{}')")
            raw.commit()
        finally:
            raw.close()
        conn = connect(self.db)
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            stamp = conn.execute("SELECT derived_expires_at_ms FROM threads").fetchone()[0]
            left = conn.execute("SELECT count(*) FROM jev_answers").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(version, USER_VERSION)
        self.assertEqual(stamp, (self.now - 31 * DAY) * 1000 + RETENTION_MS)
        self.assertEqual(left, 0)

    def test_two_commands_opening_a_v14_archive_together_both_succeed(self) -> None:
        make_legacy(self.db, 14)
        work = self.home / "work"
        work.mkdir()
        failures, homes = open_in_pairs(self.db, work)
        self.assertEqual(failures, [])
        for path in homes:
            conn = connect(path)
            try:
                version = conn.execute("PRAGMA user_version").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(version, USER_VERSION)

    def test_a_read_only_review_shows_no_answers_of_an_expired_thread(self) -> None:
        for name, age in (("stale", 31), ("fresh", 29)):
            self._thread(name, "agent-fetch", self.now - age * DAY)
        raw = sqlite3.connect(self.db)
        try:
            raw.execute(
                """
                INSERT INTO decisions(thread_pk, next_state, lane, source, origin, source_detail, rules_version, evidence, created_at)
                SELECT thread_pk, 'needs_review', 'imbox', 'rule', 'rule', 'synthetic', 'rules-v4', '[]', 1 FROM threads
                """
            )
            raw.commit()
        finally:
            raw.close()
        buf = StringIO()
        with redirect_stdout(buf):
            code = main(["--json", "--home", str(self.home), "review", "queue", "--account", "personal", "--all"])
        self.assertEqual(code, 0, buf.getvalue())
        shown = {item["thread_id"]: len(item["jev"]) for item in json.loads(buf.getvalue())["items"]}
        self.assertEqual(shown, {"stale": 0, "fresh": 1})

    def test_the_battery_stores_nothing_for_an_expired_thread(self) -> None:
        stale = self._message("stale", self.now - 31 * DAY, "please reply shared token")
        fresh = self._message("fresh", self.now - 29 * DAY, "please reply shared token")
        conn = connect(self.db)
        try:
            for thread_pk in (stale, fresh):
                self.assertIsNotNone(jev_decide(conn, thread_pk, FakeJev(), {"jev-battery": True}, self.now))
            kept = {row[0] for row in conn.execute("SELECT DISTINCT thread_pk FROM jev_answers")}
        finally:
            conn.close()
        self.assertEqual(kept, {fresh})

    def test_search_stores_no_rerank_built_from_an_expired_thread(self) -> None:
        self._message("stale", self.now - 31 * DAY, "shared token answers-query")
        fresh = self._message("fresh", self.now - 29 * DAY, "shared token")
        conn = connect(self.db)
        try:
            flags = {"search-reranker": True}
            search_messages(conn, "shared", jev=FakeJev(), config=flags)
            mixed = sorted(row[0] for row in conn.execute("SELECT thread_pk FROM jev_rerank"))
            search_messages(conn, "fresh", jev=FakeJev(), config=flags)
            alone = sorted(row[0] for row in conn.execute("SELECT thread_pk FROM jev_rerank WHERE query_text = 'fresh'"))
        finally:
            conn.close()
        self.assertEqual(mixed, [fresh])
        self.assertEqual(alone, [0, fresh])

    def _message(self, name: str, arrived: int, body: str) -> int:
        raw = sqlite3.connect(self.db)
        try:
            pk = raw.execute("INSERT INTO threads(account_id, gmail_thread_id, msg_count) VALUES (1, ?, 1) RETURNING thread_pk", (name,)).fetchone()[0]
            msg = raw.execute(
                """
                INSERT INTO messages(account_id, gmail_message_id, thread_pk, internal_date, subject, body_text, raw_sha256, provenance_hash, imported_at, door)
                VALUES (1, ?, ?, 1, ?, ?, 'raw', 'prov', ?, 'agent-fetch') RETURNING msg_pk
                """,
                (f"{name}-1", pk, name, f"{name} {body}", arrived),
            ).fetchone()[0]
            index_message(raw, msg, name, f"{name} {body}", "ada@example.com", "")
            raw.commit()
        finally:
            raw.close()
        return int(pk)

    def _thread(self, name: str, door: str, arrived: int) -> None:
        raw = sqlite3.connect(self.db)
        try:
            pk = raw.execute("INSERT INTO threads(account_id, gmail_thread_id) VALUES (1, ?) RETURNING thread_pk", (name,)).fetchone()[0]
            raw.execute(
                """
                INSERT INTO messages(account_id, gmail_message_id, thread_pk, raw_sha256, provenance_hash, imported_at, door)
                VALUES (1, ?, ?, 'raw', 'prov', ?, ?)
                """,
                (f"{name}-1", pk, arrived, door),
            )
            raw.execute("INSERT INTO jev_answers VALUES (?, 'q', 'b1', 'jev-1.13.0', 'noul', '{}')", (pk,))
            raw.execute("INSERT INTO jev_rerank VALUES ('query', ?, 'q', 'jev-1.13.0', 'v1', 0.5)", (pk,))
            raw.commit()
        finally:
            raw.close()

    def _mixed(self, name: str, arrived: int) -> None:
        self._thread(name, "owner-export", self.now - 400 * DAY)
        raw = sqlite3.connect(self.db)
        try:
            pk = raw.execute("SELECT thread_pk FROM threads WHERE gmail_thread_id = ?", (name,)).fetchone()[0]
            raw.execute(
                """
                INSERT INTO messages(account_id, gmail_message_id, thread_pk, raw_sha256, provenance_hash, imported_at, door)
                VALUES (1, ?, ?, 'raw', 'prov', ?, 'agent-fetch')
                """,
                (f"{name}-2", pk, arrived),
            )
            raw.commit()
        finally:
            raw.close()

    def _derived(self, conn: sqlite3.Connection, table: str) -> set[str]:
        rows = conn.execute(
            f"SELECT DISTINCT gmail_thread_id FROM {table} JOIN threads USING (thread_pk)"
        ).fetchall()
        return {str(row[0]) for row in rows}


if __name__ == "__main__":
    unittest.main()

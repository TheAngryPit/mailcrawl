# SPDX-License-Identifier: MIT
"""Synthetic body preservation across insertion, duplication, and completion."""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from mailcrawl.contract import MessageRec
from mailcrawl.ingest import _upsert_message
from mailcrawl.store import connect, init_account
from mailcrawl.textnorm import clean_body


def message(body, raw_form="mime"):
    return MessageRec("id", "thread", (), 0, None, "ada@example.com", None, None, None,
                      None, "Subject", None, None, body, (("x-test", "value"),), (), None,
                      "hash", None, None, None, None, None, raw_form=raw_form)


class CleanedBodyTest(unittest.TestCase):
    def test_insert_duplicate_and_complete(self):
        bodies = (None, "", "Hello example.com\n> old quote\n-- \nSignature", "Long text " * 10000)
        for body in bodies:
            with self.subTest(length=None if body is None else len(body)), tempfile.TemporaryDirectory() as tmp:
                conn = connect(init_account(Path(tmp), "personal", "ada@example.com"))
                try:
                    def upsert(item):
                        return _upsert_message(conn, account_id=1, alias="personal", source="gog-export",
                                               message=item, version="test", me="ada@example.com")[0]

                    fresh = replace(message(body), gmail_message_id="fresh", gmail_thread_id="fresh")
                    self.assertEqual(upsert(fresh), "new")
                    self.assertEqual(upsert(fresh), "dup")
                    fresh_row = conn.execute("SELECT body_text_raw, body_text FROM messages WHERE gmail_message_id = ?", ("fresh",)).fetchone()
                    self.assertEqual(tuple(fresh_row), (body, clean_body(body)))
                    record = replace(message("stale uniqueword", "record"), raw_json="{}")
                    self.assertEqual(upsert(record), "new")
                    self.assertEqual(upsert(record), "dup")
                    mime = replace(message(body), raw_sha256="mime-hash")
                    self.assertEqual(upsert(mime), "completed")
                    self.assertEqual(upsert(mime), "dup")
                    row = conn.execute("SELECT body_text_raw, body_text FROM messages WHERE gmail_message_id = 'id'").fetchone()
                    self.assertEqual(tuple(row), (body, clean_body(body)))
                    for table in ("msg_fts", "msg_trigram"):
                        self.assertIsNone(conn.execute(f"SELECT rowid FROM {table} WHERE {table} MATCH 'uniqueword'").fetchone())
                        if body and "Hello" in body:
                            self.assertIsNotNone(conn.execute(f"SELECT rowid FROM {table} WHERE {table} MATCH 'Hello'").fetchone())
                    self.assertEqual(conn.execute("SELECT count(*) FROM headers").fetchone()[0], 2)
                finally:
                    conn.close()

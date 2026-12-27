# SPDX-License-Identifier: MIT
"""Thread reads preserve attachment ordering without per-message scans."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from mailcrawl.gmailthread import gmail_thread
from mailcrawl.paths import UsageError
from mailcrawl.schema import TEXT_RULE
from mailcrawl.store import connect, init_account
from mailcrawl.threadread import thread_rows


class ThreadAttachmentsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.conn = connect(init_account(Path(self.tmp.name), "personal", "owner@example.com"))
        self.conn.execute("INSERT INTO labels(account_id,gmail_label_id,name,kind,seen_at) VALUES (1,'DRAFT','DRAFT','system',0)")
        self.thread = self.conn.execute("INSERT INTO threads(account_id,gmail_thread_id) VALUES(1,'target') RETURNING thread_pk").fetchone()[0]
        other = self.conn.execute("INSERT INTO threads(account_id,gmail_thread_id) VALUES(1,'other') RETURNING thread_pk").fetchone()[0]
        self.ids = [self._message(self.thread, f'm{i}', 3-i) for i in range(3)]
        self.noise = self._message(other, 'noise', 4)
        self.conn.executemany("INSERT INTO attachments(msg_pk,filename,mime_type) VALUES (?,?,?)", [
            (self.ids[1], 'second-a', None),
            (self.noise, 'unrelated', 'text/plain'),
            (self.ids[0], 'first-a', 'image/png'),
            (self.ids[0], '', 'text/plain'),
            (self.ids[0], None, 'text/plain'),
            (self.ids[2], 'draft.txt', 'text/plain'),
            (self.ids[1], 'second-b', 'application/pdf'),
            (self.ids[0], 'first-b', 'text/plain'),
        ])
        self.conn.executemany("INSERT INTO attachments(msg_pk,filename) VALUES (?,?)", [(self.noise, f'noise-{i}') for i in range(1000)])
        self.conn.execute("INSERT INTO message_labels(msg_pk,account_id,gmail_label_id,observed_at) VALUES (?,1,'DRAFT',0)", (self.ids[2],))
        self.conn.commit()

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def _message(self, thread, identifier, at):
        return self.conn.execute(
            "INSERT INTO messages(account_id,gmail_message_id,thread_pk,internal_date,from_hdr,body_text_raw,raw_sha256,provenance_hash,imported_at,door,text_rule) "
            "VALUES (1,?,?,?,'sender@example.com','body','raw','prov',0,'owner-export',?) RETURNING msg_pk",
            (identifier, thread, at, TEXT_RULE),
        ).fetchone()[0]

    def _trace(self, fn):
        statements = []
        self.conn.set_trace_callback(statements.append)
        try:
            value = fn()
        finally:
            self.conn.set_trace_callback(None)
        reads = [s for s in statements if 'FROM attachments WHERE' in s]
        self.assertEqual(len(reads), 1)
        return value

    def test_batch_keeps_gmail_parts_and_knowledge_names_separate(self):
        result = self._trace(lambda: thread_rows(self.conn, 'owner@example.com', 'target'))
        self.assertEqual([(r['payload']['message_id'], r['payload']['attachments']) for r in result.rows],
                         [('m1', 'second-a|second-b'), ('m0', 'first-a|first-b')])
        result, older = self._trace(lambda: gmail_thread(self.conn, 'target', owner_only=True))
        self.assertEqual(older, 0)
        messages = result['messages']
        self.assertEqual([m['id'] for m in messages], ['m2', 'm1', 'm0'])
        self.assertEqual([[p['filename'] for p in m['payload']['parts'][1:]] for m in messages],
                         [['draft.txt'], ['second-a', 'second-b'], ['first-a', 'first-b']])
        self.assertEqual(messages[1]['payload']['parts'][1]['mimeType'], 'application/octet-stream')
        self.assertEqual(messages[0]['labelIds'], ['DRAFT'])

    def test_single_message_and_owner_guard(self):
        result = self._trace(lambda: gmail_thread(self.conn, 'other', owner_only=True))
        self.assertEqual(result[0]['messages'][0]['payload']['parts'][1]['filename'], 'unrelated')
        self.conn.execute("UPDATE messages SET door='agent-fetch' WHERE msg_pk=?", (self.ids[1],))
        statements = []
        self.conn.set_trace_callback(statements.append)
        try:
            with self.assertRaises(UsageError):
                gmail_thread(self.conn, 'target', owner_only=True)
        finally:
            self.conn.set_trace_callback(None)
        self.assertFalse(any('FROM attachments' in s for s in statements))

    def test_empty_thread_returns_no_attachment_query(self):
        self.conn.execute("INSERT INTO threads(account_id,gmail_thread_id) VALUES (1,'empty')")
        statements = []
        self.conn.set_trace_callback(statements.append)
        try:
            self.assertEqual(thread_rows(self.conn, 'owner@example.com', 'empty').rows, [])
            self.assertEqual(gmail_thread(self.conn, 'empty')[0]['messages'], [])
        finally:
            self.conn.set_trace_callback(None)
        self.assertFalse(any('FROM attachments' in s for s in statements))


if __name__ == '__main__':
    unittest.main()

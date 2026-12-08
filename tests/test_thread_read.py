# SPDX-License-Identifier: MIT
"""`thread --id` writes one row per message in Knowledge's gmail-normalize shape (ISA ISC-20)."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path

from mailcrawl.cli import main
from mailcrawl.schema import TEXT_RULE

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "testdata" / "contracts" / "knowledge-gmail-normalize-4db56b1.jsonl"
TAKEOUT = ROOT / "testdata" / "fixtures" / "mbox" / "takeout.mbox"
NULLABLE = {"edited_at", "deleted_at", "reply_to_message_id", "attachments"}
REPLY_BODY = (
    "Ja, ich schicke den Vertrag Donnerstag. Grüße\n\n"
    "On Thu, Nov 20, 2026 at 9:00 AM Ann Lee <ann@example.com>\n"
    "wrote:\n"
    "> Can you send the signed pilot contract by Friday?\n"
)
INTERLEAVED = (
    "From 1767225600000000777@xxx Thu Jan 01 09:00:00 +0000 2026\n"
    "X-GM-THRID: 1767225600000000777\n"
    "X-Gmail-Labels: Inbox\n"
    "From: Bao Fixture <bao@example.com>\n"
    "Reply-To: noreply@example.com\n"
    "To: Ada Fixture <ada@example.com>\n"
    "Subject: Re: Friday\n"
    "Date: Thu, 01 Jan 2026 09:00:00 +0000\n"
    "Message-ID: <interleaved@example.com>\n"
    "MIME-Version: 1.0\n"
    'Content-Type: text/plain; charset="utf-8"\n'
    "\n"
    "Thanks, two answers.\n"
    "\n"
    "> Does Friday work?\n"
    "Yes, Friday works.\n"
    "\n"
    "On Wed, Dec 31, 2025 at 9:00 AM Ada Fixture <ada@example.com> wrote:\n"
    "> Is the room booked?\n"
    "> And the projector?\n"
    "\n"
    "The room is booked.\n"
)

HTML_ONLY = (
    "From 1767225600000000888@xxx Thu Jan 01 10:00:00 +0000 2026\n"
    "X-GM-THRID: 1767225600000000888\n"
    "X-Gmail-Labels: Inbox\n"
    "From: Bao Fixture <bao@example.com>\n"
    "To: Ada Fixture <ada@example.com>\n"
    "Subject: Re: Room\n"
    "Date: Thu, 01 Jan 2026 10:00:00 +0000\n"
    "Message-ID: <html-only@example.com>\n"
    "MIME-Version: 1.0\n"
    'Content-Type: text/html; charset="utf-8"\n'
    "\n"
    "<div dir=\"ltr\">Sounds good, see you there.</div><br>"
    "<div class=\"gmail_quote\"><div dir=\"ltr\" class=\"gmail_attr\">"
    "On Wed, Dec 31, 2025 at 9:00 AM Ada Fixture &lt;ada@example.com&gt; wrote:<br></div>"
    "<blockquote class=\"gmail_quote\">Is the room booked?<br>And the projector?</blockquote></div>\n"
)

MINUTES = (
    "From 1767225600000000999@xxx Thu Jan 01 11:00:00 +0000 2026\n"
    "X-GM-THRID: 1767225600000000999\n"
    "X-Gmail-Labels: Inbox\n"
    "From: Bao Fixture <bao@example.com>\n"
    "To: Ada Fixture <ada@example.com>\n"
    "Subject: Minutes\n"
    "Date: Thu, 01 Jan 2026 11:00:00 +0000\n"
    "Message-ID: <minutes@example.com>\n"
    "MIME-Version: 1.0\n"
    'Content-Type: text/plain; charset="utf-8"\n'
    "\n"
    "Meeting minutes follow.\n"
    "\n"
    "On Tuesday, Ada wrote:\n"
    "the budget is approved.\n"
    "\n"
    "I will send the purchase order.\n"
)


class ThreadReadTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_rows_match_what_gmail_normalize_writes_for_the_same_thread(self) -> None:
        self._cli(["init", "--account", "personal", "--email", "owner@example.com"])
        self._upstream_thread()
        rows = self._rows("18c0ffee0001")
        expected = [json.loads(line) for line in UPSTREAM.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(rows, expected)

    def test_an_imported_thread_carries_every_key_of_the_upstream_shape(self) -> None:
        self._cli(["init", "--account", "personal", "--email", "ada@example.com"])
        self._cli(["import", "mbox", str(TAKEOUT), "--alias", "personal"])
        shape = json.loads(UPSTREAM.read_text(encoding="utf-8").splitlines()[1])
        raw = sqlite3.connect(self.home / "personal.db")
        try:
            thread_ids = [row[0] for row in raw.execute("SELECT gmail_thread_id FROM threads WHERE msg_count > 0")]
        finally:
            raw.close()
        self.assertGreater(len(thread_ids), 0)
        for thread_id in thread_ids:
            rows = self._rows(thread_id)
            self.assertGreater(len(rows), 0, thread_id)
            for row in rows:
                self.assertEqual(list(row), list(shape))
                self.assertEqual(list(row["payload"]), list(shape["payload"]))
                for key, value in shape["payload"].items():
                    got = row["payload"][key]
                    if got is None:
                        self.assertIn(key, NULLABLE, key)
                    elif value is not None:
                        self.assertIsInstance(got, type(value), key)
                self.assertTrue(row["id"].startswith(thread_id + "/"))
                self.assertRegex(row["occurred_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.000Z$")
                self.assertRegex(row["sha256"], r"^[0-9a-f]{64}$")
            self.assertEqual([row["occurred_at"] for row in rows], sorted(row["occurred_at"] for row in rows))

    def test_an_imported_reply_keeps_text_written_below_a_quote_and_marks_a_noreply_reply_to_as_a_bot(self) -> None:
        self._cli(["init", "--account", "personal", "--email", "ada@example.com"])
        mbox = self.home / "interleaved.mbox"
        mbox.write_text(INTERLEAVED, encoding="utf-8")
        self._cli(["import", "mbox", str(mbox), "--alias", "personal"])
        [row] = self._rows("18867251edfa0309")
        self.assertEqual(row["payload"]["content"], "Thanks, two answers.\n\nYes, Friday works.\n\n\nThe room is booked.")
        self.assertEqual(row["payload"]["quoted_lines_removed"], 4)
        self.assertEqual(row["payload"]["author_bot"], 1)

    def test_an_html_only_reply_does_not_credit_the_quoted_message_to_its_sender(self) -> None:
        self._cli(["init", "--account", "personal", "--email", "ada@example.com"])
        mbox = self.home / "html.mbox"
        mbox.write_text(HTML_ONLY, encoding="utf-8")
        self._cli(["import", "mbox", str(mbox), "--alias", "personal"])
        [row] = self._rows(format(1767225600000000888, "x"))
        self.assertEqual(row["payload"]["content"], "Sounds good, see you there.")
        self.assertNotIn("projector", row["payload"]["content"])

    def test_an_html_only_reply_whose_attribution_names_no_address_drops_the_quote(self) -> None:
        self._cli(["init", "--account", "personal", "--email", "ada@example.com"])
        mbox = self.home / "html-name.mbox"
        mbox.write_text(HTML_ONLY.replace("1767225600000000888", "1767225600000000889").replace(" &lt;ada@example.com&gt;", ""), encoding="utf-8")
        self._cli(["import", "mbox", str(mbox), "--alias", "personal"])
        [row] = self._rows(format(1767225600000000889, "x"))
        self.assertEqual(row["payload"]["content"], "Sounds good, see you there.")

    def test_a_reply_that_reports_what_someone_wrote_keeps_its_own_text(self) -> None:
        self._cli(["init", "--account", "personal", "--email", "ada@example.com"])
        mbox = self.home / "minutes.mbox"
        mbox.write_text(MINUTES, encoding="utf-8")
        self._cli(["import", "mbox", str(mbox), "--alias", "personal"])
        [row] = self._rows(format(1767225600000000999, "x"))
        self.assertIn("I will send the purchase order.", row["payload"]["content"])
        self.assertEqual(row["payload"]["quoted_lines_removed"], 0)

    def test_an_unknown_thread_is_a_usage_error(self) -> None:
        self._cli(["init", "--account", "personal", "--email", "owner@example.com"])
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--json", "--home", str(self.home), "--config", str(self.home / "config.toml"), "thread", "--account", "personal", "--id", "nothing"])
        self.assertNotEqual(code, 0)
        self.assertEqual(json.loads(buf.getvalue())["error"], "usage")

    def _rows(self, thread_id: str) -> list[dict]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--home", str(self.home), "--config", str(self.home / "config.toml"), "thread", "--account", "personal", "--id", thread_id])
        self.assertEqual(code, 0, buf.getvalue())
        return [json.loads(line) for line in buf.getvalue().splitlines()]

    def _cli(self, args: list[str]) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--json", "--home", str(self.home), "--config", str(self.home / "config.toml"), *args])
        self.assertEqual(code, 0, buf.getvalue())

    def _upstream_thread(self) -> None:
        raw = sqlite3.connect(self.home / "personal.db")
        try:
            thread = raw.execute(
                "INSERT INTO threads(account_id, gmail_thread_id, msg_count) VALUES (1, '18c0ffee0001', 3) RETURNING thread_pk"
            ).fetchone()[0]
            for label in ("SENT", "INBOX", "UNREAD", "CATEGORY_PROMOTIONS", "DRAFT"):
                raw.execute(
                    "INSERT INTO labels(account_id, gmail_label_id, name, kind, seen_at) VALUES (1, ?, ?, 'system', 0)",
                    (label, label),
                )
            reply = self._message(raw, thread, "18c0ffee0002", "2026-11-21T09:00:00Z", 1, "Owner <owner@example.com>", "ann@example.com", None, "Re: Pilot contract", REPLY_BODY, None, "<a1@example.com>")
            first = self._message(raw, thread, "18c0ffee0001", "2026-11-20T17:00:00Z", 0, "Ann Lee <ann@example.com>", "owner@example.com", '"Lee, Bo" <bo@example.com>', "Pilot contract", "Can you send the signed pilot contract by Friday?", "<a1@example.com>", None)
            draft = self._message(raw, thread, "18c0ffee0003", "2026-11-21T10:00:00Z", 1, "owner@example.com", None, None, None, "unsent", None, None)
            for msg, labels in ((reply, ("SENT",)), (first, ("INBOX", "UNREAD", "CATEGORY_PROMOTIONS")), (draft, ("DRAFT",))):
                for label in labels:
                    raw.execute(
                        "INSERT INTO message_labels(msg_pk, account_id, gmail_label_id, observed_at) VALUES (?, 1, ?, 0)",
                        (msg, label),
                    )
            raw.execute(
                "INSERT INTO attachments(msg_pk, filename, mime_type) VALUES (?, 'pilot.pdf', 'application/pdf')",
                (reply,),
            )
            raw.commit()
        finally:
            raw.close()

    def _message(
        self,
        raw: sqlite3.Connection,
        thread: int,
        message_id: str,
        at: str,
        from_me: int,
        from_hdr: str,
        to_hdr: str | None,
        cc_hdr: str | None,
        subject: str | None,
        body: str,
        rfc_id: str | None,
        in_reply_to: str | None,
    ) -> int:
        stamp = int(datetime.fromisoformat(at).timestamp())
        return int(
            raw.execute(
                """
                INSERT INTO messages(account_id, gmail_message_id, thread_pk, internal_date, is_from_me, from_hdr, to_hdr, cc_hdr,
                                     subject, body_text_raw, rfc822_message_id, in_reply_to, raw_sha256, provenance_hash, imported_at, door, text_rule)
                VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'raw', 'prov', 0, 'owner-export', ?) RETURNING msg_pk
                """,
                (message_id, thread, stamp, from_me, from_hdr, to_hdr, cc_hdr, subject, body, rfc_id, in_reply_to, TEXT_RULE),
            ).fetchone()[0]
        )


if __name__ == "__main__":
    unittest.main()

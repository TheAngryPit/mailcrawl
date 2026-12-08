# SPDX-License-Identifier: MIT
"""Each row records the text rule that wrote it, so a Takeout reimport re-derives rows an older rule wrote (ISC-20)."""

import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from mailcrawl.cli import main
from mailcrawl.contract import CONTRACT_V0
from mailcrawl.ingest import import_gog_export
from mailcrawl.mcp import serve
from mailcrawl.schema import USER_VERSION
from mailcrawl.store import connect, init_account
from tests.legacy import make_legacy, open_in_pairs
from tests.test_thread_read import HTML_ONLY

OLDER_TEXT = (
    "Sounds good, see you there.\n\nOn Wed, Dec 31, 2025 at 9:00 AM Ada Fixture <ada@example.com> wrote:"
    "\n\nIs the room booked?\nAnd the projector?"
)
THREAD = format(1767225600000000888, "x")
DRAFT_REPLY = (
    "From 1767225600000000889@xxx Thu Jan 01 10:30:00 +0000 2026\n"
    "X-GM-THRID: 1767225600000000888\n"
    "X-Gmail-Labels: Drafts\n"
    "From: Ada Fixture <ada@example.com>\n"
    "To: Bao Fixture <bao@example.com>\n"
    "Subject: Re: Room\n"
    "Date: Thu, 01 Jan 2026 10:30:00 +0000\n"
    "Message-ID: <draft-reply@example.com>\n"
    "\n"
    "Not sent yet.\n"
)


class TextRuleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.db = self.home / "personal.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_a_takeout_reimport_rederives_a_reply_an_older_rule_stored(self) -> None:
        mbox = self._older_archive()
        [row], _code, _warning = self._thread_cli()
        self.assertIn("projector", row["payload"]["content"])

        self._cli(["import", "mbox", str(mbox), "--alias", "personal"])

        [row], _code, _warning = self._thread_cli()
        self.assertEqual(row["payload"]["content"], "Sounds good, see you there.")

    def test_thread_and_mcp_warn_about_rows_an_older_rule_stored_and_keep_their_rows(self) -> None:
        mbox = self._older_archive()
        [served] = self._mcp_thread()
        rows, code, warning = self._thread_cli()
        self.assertEqual(served["structuredContent"]["rows"], rows)
        self.assertEqual(served["structuredContent"]["older_rule_messages"], 1)
        self.assertEqual(code, 4)
        self.assertEqual(len(served["content"]), 2)
        self.assertIn("older text rule", served["content"][1]["text"])
        self.assertIn("older text rule", warning)
        self.assertIn("same message bytes", warning)
        self.assertIn("mailcrawl fetch", warning)

        self._cli(["import", "mbox", str(mbox), "--alias", "personal"])

        [served] = self._mcp_thread()
        rows, code, warning = self._thread_cli()
        self.assertEqual(served["structuredContent"]["rows"], rows)
        self.assertEqual(served["structuredContent"]["older_rule_messages"], 0)
        self.assertEqual(code, 0)
        self.assertEqual(len(served["content"]), 1)
        self.assertEqual(warning, "")

    def test_a_draft_an_older_rule_stored_does_not_mark_the_thread_stale(self) -> None:
        self._cli(["init", "--account", "personal", "--email", "ada@example.com"])
        mbox = self.home / "takeout.mbox"
        mbox.write_text(HTML_ONLY + "\n" + DRAFT_REPLY, encoding="utf-8")
        self._cli(["import", "mbox", str(mbox), "--alias", "personal"])
        raw = sqlite3.connect(self.db)
        try:
            raw.execute("UPDATE messages SET text_rule = NULL WHERE rfc822_message_id = '<draft-reply@example.com>'")
            raw.commit()
        finally:
            raw.close()

        [served] = self._mcp_thread()
        rows, code, warning = self._thread_cli()

        self.assertEqual([row["payload"]["content"] for row in rows], ["Sounds good, see you there."])
        self.assertEqual(code, 0)
        self.assertEqual(warning, "")
        self.assertEqual(served["structuredContent"]["older_rule_messages"], 0)

    def test_only_the_source_that_stored_a_row_refreshes_it_as_the_warning_says(self) -> None:
        self._cli(["init", "--account", "personal", "--email", "ada@example.com"])
        folder = self.home / "gog"
        folder.mkdir()
        message = {
            "example_message_id": THREAD,
            "example_thread_id": THREAD,
            "example_label_ids": ["INBOX"],
            "example_date": 1767261600,
            "example_from": "Bao Fixture <bao@example.com>",
            "example_html": "<div>Sounds good, see you there.</div><blockquote>Is the room booked?</blockquote>",
        }
        document = {"schema": CONTRACT_V0, "example_manifest": {"messages": 1}, "example_messages": [message]}
        (folder / "export.json").write_text(json.dumps(document), encoding="utf-8")
        self._import_gog(folder)
        raw = sqlite3.connect(self.db)
        try:
            raw.execute("UPDATE messages SET body_text_raw = ?, text_rule = NULL", (OLDER_TEXT,))
            raw.commit()
        finally:
            raw.close()
        mbox = self.home / "takeout.mbox"
        mbox.write_text(HTML_ONLY, encoding="utf-8")

        self._cli(["import", "mbox", str(mbox), "--alias", "personal"])
        _rows, code, warning = self._thread_cli()
        self.assertEqual(code, 4)
        self.assertIn("A Takeout import does not refresh a message a gog export or a fetch stored", warning)

        self._import_gog(folder)
        [row], code, warning = self._thread_cli()
        self.assertEqual(code, 0)
        self.assertEqual(row["payload"]["content"], "Sounds good, see you there.")

    def _import_gog(self, folder: Path) -> None:
        conn = connect(self.db)
        try:
            import_gog_export(conn, alias="personal", export_dir=folder, taxonomy_path=None, account_email="ada@example.com")
        finally:
            conn.close()

    def _older_archive(self) -> Path:
        self._cli(["init", "--account", "personal", "--email", "ada@example.com"])
        mbox = self.home / "takeout.mbox"
        mbox.write_text(HTML_ONLY, encoding="utf-8")
        self._cli(["import", "mbox", str(mbox), "--alias", "personal"])
        raw = sqlite3.connect(self.db)
        try:
            raw.execute("UPDATE messages SET body_text_raw = ?", (OLDER_TEXT,))
            if "text_rule" in {str(row[1]) for row in raw.execute("PRAGMA table_info(messages)")}:
                raw.execute("ALTER TABLE messages DROP COLUMN text_rule")
            raw.execute("PRAGMA user_version = 15")
            raw.commit()
            raw.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            raw.close()
        return mbox

    def _thread_cli(self) -> tuple[list[dict], int, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main(["--home", str(self.home), "--config", str(self.home / "config.toml"), "thread", "--account", "personal", "--id", THREAD])
        return [json.loads(line) for line in out.getvalue().splitlines() if line.strip()], code, err.getvalue()

    def _mcp_thread(self) -> list[dict]:
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "thread", "arguments": {"account": "personal", "id": THREAD}}}
        stdout = io.StringIO()
        serve(io.StringIO(json.dumps(request) + "\n"), stdout, home=str(self.home), config=str(self.home / "config.toml"))
        return [json.loads(line)["result"] for line in stdout.getvalue().splitlines()]

    def test_v15_archive_gains_the_rule_column_in_place(self) -> None:
        init_account(self.home, "personal", "ada@example.com")
        make_legacy(self.db, 15)
        conn = connect(self.db)
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            rules = [row[0] for row in conn.execute("SELECT text_rule FROM messages")]
        finally:
            conn.close()
        self.assertEqual(version, USER_VERSION)
        self.assertEqual(rules, [None, None])

    def test_two_commands_opening_a_v15_archive_together_both_succeed(self) -> None:
        init_account(self.home, "personal", "ada@example.com")
        make_legacy(self.db, 15)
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


    def _cli(self, args: list[str]) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--json", "--home", str(self.home), "--config", str(self.home / "config.toml"), *args])
        self.assertEqual(code, 0, buf.getvalue())


if __name__ == "__main__":
    unittest.main()

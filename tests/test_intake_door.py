# SPDX-License-Identifier: MIT
"""Every stored message records the intake door it first came through (ADR 0001)."""

import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from mailcrawl.cli import main
from mailcrawl.store import connect, init_account

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "testdata" / "fixtures" / "gog-export" / "native"
TAKEOUT = ROOT / "testdata" / "fixtures" / "mbox" / "takeout.mbox"


def _insert_message(conn: sqlite3.Connection, gmail_id: str, door: object) -> None:
    conn.execute(
        """
        INSERT INTO messages(
          account_id, gmail_message_id, thread_pk, raw_sha256,
          provenance_hash, imported_at, door
        ) VALUES (1, ?, 1, 'raw', 'prov', 1, ?)
        """,
        (gmail_id, door),
    )


class IntakeDoorTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_v11_archive_rows_migrate_to_owner_export(self) -> None:
        db = init_account(self.home, "vcl", "ada@example.com")
        conn = sqlite3.connect(db)
        try:
            conn.execute("DROP TRIGGER IF EXISTS messages_door_insert")
            conn.execute("DROP TRIGGER IF EXISTS messages_door_update")
            columns = {row[1] for row in conn.execute("PRAGMA table_info(messages)")}
            if "door" in columns:
                conn.execute("ALTER TABLE messages DROP COLUMN door")
            conn.execute("PRAGMA user_version = 11")
            conn.execute("INSERT INTO threads(account_id, gmail_thread_id) VALUES (1, 't1')")
            for gmail_id in ("m1", "m2"):
                conn.execute(
                    """
                    INSERT INTO messages(
                      account_id, gmail_message_id, thread_pk, raw_sha256,
                      provenance_hash, imported_at
                    ) VALUES (1, ?, 1, 'raw', 'prov', 1)
                    """,
                    (gmail_id,),
                )
            conn.commit()
        finally:
            conn.close()

        conn = connect(db)
        try:
            doors = conn.execute("SELECT gmail_message_id, door FROM messages ORDER BY 1").fetchall()
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            with self.assertRaises(sqlite3.IntegrityError):
                _insert_message(conn, "m3", None)
        finally:
            conn.close()
        self.assertEqual(version, 12)
        self.assertEqual([tuple(row) for row in doors], [("m1", "owner-export"), ("m2", "owner-export")])

    def test_missing_or_unknown_door_is_refused(self) -> None:
        db = init_account(self.home, "vcl", "ada@example.com")
        conn = connect(db)
        try:
            conn.execute("INSERT INTO threads(account_id, gmail_thread_id) VALUES (1, 't1')")
            for bad in (None, "webhook", ""):
                with self.subTest(door=bad), self.assertRaises(sqlite3.IntegrityError):
                    _insert_message(conn, f"bad-{bad}", bad)
            _insert_message(conn, "fetched", "agent-fetch")
            _insert_message(conn, "exported", "owner-export")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("UPDATE messages SET door = NULL WHERE gmail_message_id = 'fetched'")
            stored = dict(conn.execute("SELECT gmail_message_id, door FROM messages").fetchall())
        finally:
            conn.close()
        self.assertEqual(stored, {"fetched": "agent-fetch", "exported": "owner-export"})

    def test_both_export_importers_record_the_owner_export_door(self) -> None:
        self._json(["init", "--account", "vcl", "--email", "ada@example.com"])
        gog = self._json(["import", "gog-export", "--account", "vcl", "--dir", str(NATIVE)])
        mbox = self._json(["import", "mbox", str(TAKEOUT), "--alias", "vcl"])
        conn = connect(self.home / "vcl.db")
        try:
            doors = conn.execute("SELECT door, count(*) FROM messages GROUP BY door").fetchall()
        finally:
            conn.close()
        self.assertGreater(int(gog["n_new"]), 0)
        self.assertGreater(int(mbox["n_new"]), 0)
        self.assertEqual(
            [tuple(row) for row in doors],
            [("owner-export", int(gog["n_new"]) + int(mbox["n_new"]))],
        )

    def test_two_commands_opening_a_v11_archive_together_both_succeed(self) -> None:
        source = self._v11_archive()
        env = {**os.environ, "http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9"}
        failures = []
        for pair in range(12):
            home = self.home / f"pair-{pair}"
            home.mkdir(mode=0o700)
            shutil.copy2(source, home / "personal.db")
            command = [sys.executable, "-m", "mailcrawl", "--json", "--home", str(home), "stats", "--account", "personal"]
            procs = [
                subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                for _ in range(2)
            ]
            for proc in procs:
                out, err = proc.communicate(timeout=60)
                if proc.returncode != 0:
                    failures.append((pair, proc.returncode, out.strip(), err.strip()[-200:]))
            conn = connect(home / "personal.db")
            try:
                doors = conn.execute("SELECT door FROM messages").fetchall()
                version = conn.execute("PRAGMA user_version").fetchone()[0]
            finally:
                conn.close()
            self.assertEqual(version, 12)
            self.assertEqual({row[0] for row in doors}, {"owner-export"})
        self.assertEqual(failures, [])

    def _v11_archive(self) -> Path:
        home = self.home / "source"
        home.mkdir(mode=0o700)
        db = init_account(home, "personal", "ada@example.com")
        conn = sqlite3.connect(db)
        try:
            conn.execute("DROP TRIGGER messages_door_insert")
            conn.execute("DROP TRIGGER messages_door_update")
            conn.execute("ALTER TABLE messages DROP COLUMN door")
            conn.execute("PRAGMA user_version = 11")
            conn.execute("INSERT INTO threads(account_id, gmail_thread_id) VALUES (1, 't1')")
            conn.execute(
                """
                INSERT INTO messages(
                  account_id, gmail_message_id, thread_pk, raw_sha256,
                  provenance_hash, imported_at
                ) VALUES (1, 'm1', 1, 'raw', 'prov', 1)
                """
            )
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
        return db

    def _json(self, args: list[str]) -> dict[str, object]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--json", "--home", str(self.home), *args])
        doc = json.loads(buf.getvalue())
        self.assertEqual(code, 0, doc)
        return doc


if __name__ == "__main__":
    unittest.main()

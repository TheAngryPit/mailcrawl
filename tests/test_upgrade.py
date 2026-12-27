# SPDX-License-Identifier: MIT
"""Open, rehearse and recover one synthetic account across SQLite versions."""
import contextlib
import hashlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from mailcrawl.cli import main
from mailcrawl.schema import USER_VERSION
from mailcrawl.store import connect, init_account, migrate
from tests.legacy import make_legacy, open_in_pairs


class ArchiveUpgradeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "archive with spaces"
        self.path = init_account(self.home, "personal", "a@example.com")
        self.config = self.root / "config.toml"
        self.config.write_text('[accounts.personal]\nemail="a@example.com"\n')
        self.backups = self.home / ".mailcrawl-backups"

    def cli(self, *args, code=0):
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream), contextlib.redirect_stderr(io.StringIO()):
            actual = main(["--json", "--home", str(self.home), "--config", str(self.config),
                           args[0], "--account", "personal", *map(str, args[1:])])
        self.assertEqual(actual, code, stream.getvalue())
        return json.loads(stream.getvalue())

    def version(self, path):
        with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute("PRAGMA user_version").fetchone()[0]

    def test_stats_automatically_upgrades_once_and_recovery_is_separate(self):
        make_legacy(self.path, 11)
        with contextlib.closing(sqlite3.connect(self.path)) as writer:
            writer.execute("INSERT INTO cursors VALUES (1,'gmail-mcp-sync','private-checkpoint',42)")
            writer.commit()
            self.assertTrue(Path(str(self.path) + "-wal").stat().st_size)
            self.cli("stats")
            self.assertEqual(self.version(self.path), USER_VERSION)
        self.cli("stats")
        backup, = self.backups.glob("*.sqlite")
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.backups.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.version(backup), 11)
        dest = self.root / "recovery"
        self.cli("recover", "--backup", backup.name, "--output-dir", dest)
        restored = dest / "personal.db"
        self.assertEqual(self.version(restored), 11)
        for f in (restored, self.path):
            with contextlib.closing(sqlite3.connect(f)) as db:
                self.assertEqual(db.execute("SELECT value FROM cursors").fetchone()[0], "private-checkpoint")
                self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0], 2)
        self.cli("recover", "--backup", backup.name, "--output-dir", self.home, code=2)
        self.assertEqual(self.version(self.path), USER_VERSION)

    def test_check_does_not_change_the_source(self):
        make_legacy(self.path, 17)
        data = self.path.read_bytes()
        result = self.cli("upgrade", "--check")
        self.assertEqual((result["before"], result["after"]), (17, USER_VERSION))
        self.assertEqual(self.path.read_bytes(), data)
        self.assertFalse(self.backups.exists())
        report = self.cli("upgrade")
        self.assertEqual(report["before"], 17)
        self.assertEqual(self.cli("upgrade")["backups"], report["backups"])
        self.assertEqual(len(report["backups"]), 1)

    def test_late_failure_rolls_back_the_whole_chain(self):
        make_legacy(self.path, 11)

        def refuse_final_version(action, name, value, database, source):
            if action == sqlite3.SQLITE_PRAGMA and name == "user_version" and value == str(USER_VERSION):
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            columns = list(db.execute("PRAGMA table_info(messages)"))
            db.set_authorizer(refuse_final_version)
            with self.assertRaises(sqlite3.DatabaseError) as failure:
                migrate(db, archive=self.path)
            self.assertEqual(failure.exception.sqlite_errorcode, sqlite3.SQLITE_AUTH)
            self.assertFalse(db.in_transaction)
            self.assertEqual(list(db.execute("PRAGMA table_info(messages)")), columns)
        self.assertEqual(self.version(self.path), 11)
        with contextlib.closing(connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], USER_VERSION)

    def test_backup_failure_blocks_migration_and_tampering_blocks_recovery(self):
        make_legacy(self.path, 17)
        self.backups.symlink_to(self.root, target_is_directory=True)
        self.cli("upgrade", code=1)
        self.assertEqual(self.version(self.path), 17)
        self.backups.unlink()
        backup, = self.cli("upgrade")["backups"]
        with (self.backups / backup).open("ab") as out:
            out.write(b"changed")
        dest = self.root / "restore"
        self.cli("recover", "--backup", backup, "--output-dir", dest, code=1)
        self.assertFalse(dest.exists())
        self.cli("recover", "--backup", "../" + backup, "--output-dir", dest, code=2)
        self.assertFalse(dest.exists())

    def test_two_writers_share_one_pre_migration_backup(self):
        make_legacy(self.path, 11)
        failures, paths = open_in_pairs(self.path, self.root, pairs=2)
        self.assertEqual(failures, [])
        for path in paths:
            self.assertEqual(self.version(path), USER_VERSION)
            backup, = (path.parent / ".mailcrawl-backups").glob("*.sqlite")
            self.assertEqual(self.version(backup), 11)

    def test_stats_waits_for_a_slow_legacy_migration(self):
        make_legacy(self.path, 12, gmail_ids=("m1",))
        ready = self.root / "migration-ready"
        hold = """
import contextlib, os, runpy, sys, time
import mailcrawl.store
original = mailcrawl.store.protect
@contextlib.contextmanager
def slow(*args, **kwargs):
    with original(*args, **kwargs):
        open(os.environ['PROBE_READY'], 'w').close()
        time.sleep(6.5)
        yield
mailcrawl.store.protect = slow
sys.argv = ['mailcrawl', *sys.argv[1:]]
runpy.run_module('mailcrawl', run_name='__main__')
"""
        args = ["--json", "--home", str(self.home), "stats", "--account", "personal"]
        first = subprocess.Popen([sys.executable, "-c", hold, *args], cwd=Path(__file__).resolve().parents[1],
                                 env={**os.environ, "PROBE_READY": str(ready)},
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 15
            while not ready.exists() and first.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertTrue(ready.exists(), "first migration did not acquire the write lock")
            second = subprocess.run([sys.executable, "-m", "mailcrawl", *args],
                                    cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, timeout=20)
            out, err = first.communicate(timeout=20)
            self.assertEqual(first.returncode, 0, (out, err))
            self.assertEqual(second.returncode, 0, (second.stdout, second.stderr))
            self.assertEqual(json.loads(second.stdout)["messages"], 1)
            backup, = self.backups.glob("*.sqlite")
            self.assertEqual(self.version(backup), 12)
            with contextlib.closing(connect(self.path)) as db:
                self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
                self.assertEqual(db.execute("SELECT archive_key FROM messages").fetchone()[0], "gmail:personal/m1")
        finally:
            if first.poll() is None:
                first.kill()
                first.communicate()

    def test_legacy_migration_keeps_connection_busy_timeouts(self):
        make_legacy(self.path, 12)
        with contextlib.closing(connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 5000)
        other = self.root / "other"
        other.mkdir(mode=0o700)
        path = init_account(other, "personal", "a@example.com")
        make_legacy(path, 12)
        with contextlib.closing(sqlite3.connect(path, timeout=0.25)) as db:
            migrate(db, archive=path)
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 250)

    def test_valid_sql_that_loses_a_checkpoint_is_rolled_back(self):
        make_legacy(self.path, 11)
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                INSERT INTO cursors VALUES (1,'gmail-mcp-sync','keep',1);
                CREATE TRIGGER lose_checkpoint AFTER UPDATE OF door ON messages
                BEGIN DELETE FROM cursors; END;
            """)
        for args in [("--check",), ()]:
            self.assertEqual(self.cli("upgrade", *args, code=1)["error"], "upgrade_failed")
            self.assertEqual(self.version(self.path), 11)
            with contextlib.closing(sqlite3.connect(self.path)) as db:
                self.assertEqual(db.execute("SELECT value FROM cursors").fetchone()[0], "keep")
        backup, = self.backups.glob("*.sqlite")
        self.assertEqual(self.version(backup), 11)

    def test_interrupted_writer_leaves_original_and_can_retry(self):
        make_legacy(self.path, 11)
        run = subprocess.run([sys.executable, "-c", """
import os, sqlite3, sys
from pathlib import Path
from mailcrawl.schema import USER_VERSION
from mailcrawl.store import migrate
path = Path(sys.argv[1])
db = sqlite3.connect(path, cached_statements=0)
db.row_factory = sqlite3.Row
final_version = False
def interrupt(action, name, value, database, source):
    global final_version
    if action == sqlite3.SQLITE_PRAGMA and name == "user_version" and value == str(USER_VERSION):
        final_version = True
    if final_version and action == sqlite3.SQLITE_TRANSACTION and name == "COMMIT":
        os._exit(42)
    return sqlite3.SQLITE_OK
db.set_authorizer(interrupt)
migrate(db, archive=path)
""", str(self.path)], cwd=Path(__file__).resolve().parents[1], timeout=30)
        self.assertEqual(run.returncode, 42)
        self.assertEqual(self.version(self.path), 11)
        self.assertEqual(self.cli("upgrade")["after"], USER_VERSION)
        self.assertEqual(len(list(self.backups.glob("*.sqlite"))), 1)

    def test_unversioned_nonempty_and_future_files_are_never_adopted(self):
        for version in (0, USER_VERSION + 1):
            with contextlib.closing(sqlite3.connect(self.path)) as db:
                db.execute(f"PRAGMA user_version = {version}")
            for command in ("stats", "upgrade"):
                self.assertEqual(self.cli(command, code=3)["error"], "unsupported_schema")
                self.assertEqual(self.version(self.path), version)
            self.assertFalse(self.backups.exists())

    def test_current_schema_is_validated_without_taking_a_backup(self):
        self.assertEqual(self.cli("upgrade")["backups"], [])
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.execute("DROP TABLE cursors")
        for args in [("--check",), ()]:
            self.assertEqual(self.cli("upgrade", *args, code=1)["error"], "upgrade_failed")
        self.assertFalse(self.backups.exists())

    def test_recovery_works_even_when_the_original_is_missing(self):
        make_legacy(self.path, 17)
        self.cli("stats")
        self.path.unlink()
        (self.backups / "personal.v17.invalid.sqlite").touch()
        backup, = self.cli("upgrade", "--list-backups")["backups"]
        dest = self.root / "restore"
        self.cli("recover", "--backup", backup, "--output-dir", dest)
        self.assertEqual(self.version(dest / self.path.name), 17)
        self.assertFalse(self.path.exists())

    def test_dangling_reference_blocks_upgrade_before_schema_changes(self):
        make_legacy(self.path, 17)
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("UPDATE messages SET thread_pk=987654")
            db.commit()
        self.assertEqual(self.cli("upgrade", code=1)["error"], "upgrade_failed")
        self.assertEqual(self.version(self.path), 17)
        self.assertFalse(list(self.backups.iterdir()))

    def test_linked_archive_uses_selected_alias_and_real_backup_directory(self):
        make_legacy(self.path, 17)
        real = self.root / "volume" / "inbox.sqlite"
        real.parent.mkdir()
        self.path.rename(real)
        self.path.symlink_to(real)
        self.assertEqual(self.cli("upgrade", "--check")["before"], 17)
        self.assertEqual(self.version(real), 17)
        self.cli("stats")
        backup, = self.cli("upgrade")["backups"]
        self.assertEqual(self.cli("upgrade", "--list-backups")["backups"], [backup])
        self.assertTrue((real.parent / ".mailcrawl-backups" / backup).is_file())
        self.assertFalse(self.backups.exists())
        self.assertTrue(self.path.is_symlink())
        dest = self.root / "restored"
        self.cli("recover", "--backup", backup, "--output-dir", dest)
        self.assertEqual(self.version(dest / self.path.name), 17)

    def test_explicit_upgrade_secures_existing_files_but_rehearsal_leaves_modes_alone(self):
        make_legacy(self.path, 17)
        with contextlib.closing(sqlite3.connect(self.path)) as writer:
            writer.execute("SELECT count(*) FROM messages").fetchone()
            files = [Path(str(self.path) + suffix) for suffix in ("", "-wal", "-shm")]
            for path in files:
                path.chmod(0o644)
            self.cli("upgrade", "--check")
            for path in files:
                self.assertEqual(path.stat().st_mode & 0o777, 0o644)
            self.cli("upgrade")
            for path in files:
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_missing_required_columns_prevent_success(self):
        for version in (USER_VERSION, 17):
            for table, field in (
                ("cursors", "value"), ("threads", "change_seq"),
                ("messages", "raw_path"), ("messages", "raw_json"),
            ):
                with self.subTest(version=version, table=table):
                    self.path.unlink()
                    init_account(self.home, "personal", "a@example.com")
                    if version == 17:
                        make_legacy(self.path, version)
                    with contextlib.closing(sqlite3.connect(self.path)) as db:
                        db.execute(f"ALTER TABLE {table} RENAME COLUMN {field} TO obsolete")
                    for args in [("--check",), ()]:
                        self.assertEqual(self.cli("upgrade", *args, code=1)["error"], "upgrade_failed")
                        self.assertEqual(self.version(self.path), version)

    def test_recovery_rejects_an_incomplete_legacy_snapshot_even_with_a_valid_checksum(self):
        make_legacy(self.path, 17)
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.execute("ALTER TABLE messages RENAME COLUMN raw_path TO obsolete")
        data = self.path.read_bytes()
        backup = f"personal.v17.{hashlib.sha256(data).hexdigest()}.sqlite"
        self.backups.mkdir(mode=0o700)
        (self.backups / backup).write_bytes(data)
        dest = self.root / "restored"
        result = self.cli("recover", "--backup", backup, "--output-dir", dest, code=1)
        self.assertIn("columns", result["detail"])
        self.assertFalse(dest.exists())
        self.assertEqual(self.version(self.path), 17)

# SPDX-License-Identifier: MIT
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing

BIN = Path(sys.argv[1]).resolve(strict=True)
SRC = Path(__file__).resolve().parent
RULES = SRC.parents[2] / "testdata/rules-v0.json"
RESERVED = ("personal.db-journal", "personal.db-shm", "personal.db-wal", "other.db", "OTHER.DB-ShM")


class Isolation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/private/tmp", prefix="mailcrawl-p10.")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.home.mkdir(mode=0o700)
        self.archive = self.root / "archive"
        self.config = self.root / "settings.toml"
        self.db = self.archive / "personal.db"
        self.rules = self.root / "rules.json"
        shutil.copyfile(RULES, self.rules)
        self.invoke("init", "--email", "owner@example.com")
        mbox = self.root / "fixture.mbox"
        mbox.write_text("".join(f"""From {mid}@example.com Thu Jan 02 10:00:00 +0000 2020
X-GM-THRID: 1501
X-Gmail-Labels: INBOX
From: Sender <sender@example.com>
To: Owner <owner@example.com>
Subject: Orchid notes
Message-ID: <m{mid}@example.com>
Date: Thu, 02 Jan 2020 10:00:00 +0000
Content-Type: text/plain; charset=UTF-8

The orchid is red in {mid}.

""" for mid in (1501, 1502)))
        self.assertEqual(self.invoke("import", "mbox", mbox)["n_new"], 2)
        self.config.write_text(self.config.read_text() + '\n[inference]\nembeddings=true\nsearch-embedding=true\nembedder="fake"\n')

    def invoke(self, *args, status=0):
        result = subprocess.run(
            [BIN, "--json", "--home", self.archive, "--config", self.config, *args, "--account", "personal"],
            cwd=self.root, env={"HOME": str(self.home), "PATH": "/nonexistent", "TMPDIR": str(self.root)},
            capture_output=True, text=True, input="", timeout=20,
        )
        self.assertEqual(result.returncode, status, (args[0], result.stdout[:160], result.stderr[:120]))
        self.assertNotIn("MIXED_BODY", result.stdout + result.stderr)
        reply = json.loads(result.stdout)
        self.assertEqual(reply["ok"], status == 0)
        return reply

    def alter(self, sql):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.executescript(sql)
            db.commit()

    def snapshot(self):
        with closing(sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True)) as db:
            return (db.execute("PRAGMA user_version").fetchone(), db.execute("PRAGMA journal_mode").fetchone(),
                    db.execute("SELECT count(*) FROM jev_rerank").fetchone(), db.total_changes,
                    list(db.execute("SELECT * FROM threads")), list(db.execute("SELECT * FROM decisions")))

    def test_wrong_config_precedes_purge_and_migration(self):
        self.alter("""PRAGMA journal_mode=DELETE;
                      UPDATE threads SET derived_expires_at_ms=1;
                      INSERT INTO jev_rerank SELECT 'orchid',thread_pk,'question','fake','1',1.0 FROM threads;""")
        self.config.write_text(self.config.read_text().replace("owner@example.com", "wrong@example.com"))
        for version in (18, 17):
            self.alter(f"PRAGMA user_version={version}")
            before = self.snapshot()
            with self.subTest(version=version):
                self.invoke("stats", status=2)
                self.assertEqual(before, self.snapshot())
                self.assertFalse((self.archive / ".mailcrawl-backups").exists())

    def test_wrong_config_explicit_upgrade(self):
        self.alter("PRAGMA user_version=17")
        self.config.write_text(self.config.read_text().replace("owner@example.com", "wrong@example.com"))
        before = self.snapshot()
        self.invoke("upgrade", status=2)
        self.assertEqual(before, self.snapshot())
        self.assertFalse((self.archive / ".mailcrawl-backups").exists())

    def test_home_named_images(self):
        self.archive = self.root / "images"
        self.config = self.archive / "config.toml"
        self.invoke("init", "--email", "owner@example.com")
        self.invoke("stats")
        self.assertTrue(self.config.is_file())

    def test_exports_distinguish_blob_storage_from_report_folders(self):
        cmd = ("dry-run", "--rules", self.rules, "--export-decisions")
        for name in ("images", "attachments"):
            with self.subTest(directory=name):
                storage = self.archive / name
                storage.mkdir(mode=0o700, exist_ok=True)
                target = storage / "decisions.csv"
                self.invoke(*cmd, target, status=2)
                self.assertFalse(target.exists())
            with self.subTest(report=name):
                reports = self.archive / "reports" / name
                reports.mkdir(mode=0o700, parents=True)
                target = reports / "decisions.csv"
                self.invoke(*cmd, target)
                self.assertTrue(target.is_file())

    def test_csv_reserved_names(self):
        for prefix, flag in ((("dry-run",), "--export-decisions"), (("rules", "--reevaluate"), "--csv")):
            for name in RESERVED:
                target = self.archive / name
                with self.subTest(command=prefix, name=name):
                    self.assertFalse(target.exists())
                    self.invoke(*prefix, "--rules", self.rules, flag, target, status=2)
                    self.assertFalse(target.exists())
            safe = self.archive / "decision-plan.csv"
            self.invoke(*prefix, "--rules", self.rules, flag, safe)
            self.assertTrue(safe.is_file())
            self.invoke("stats")

    def test_recovery_reserved_names(self):
        self.alter("PRAGMA user_version=17")
        self.invoke("upgrade")
        name = next((self.archive / ".mailcrawl-backups").glob("*.sqlite")).name
        cmd = ("recover", "--backup", name, "--output-dir")
        self.invoke(*cmd, self.root, status=2)
        self.assertFalse((self.root / "personal.db").exists())
        for reserved in (*RESERVED, "images", "attachments"):
            target = self.archive / reserved
            with self.subTest(name=reserved):
                self.invoke(*cmd, target, status=2)
                self.assertFalse(target.exists())
        self.invoke(*cmd, self.root / "recovered")
        self.assertTrue((self.root / "recovered" / "personal.db").is_file())
        self.invoke("stats")

    def check_reads(self, damage):
        self.invoke("embed")
        self.invoke("review", "queue", "--all")
        self.invoke("search", "--semantic", "orchid")
        self.alter(damage)
        before = self.snapshot()
        for args in (("threads", "--changed-since", "0"), ("thread", "--id", "5dd"),
                     ("review", "queue", "--all"), ("rules", "--rules", self.rules),
                     ("search", "orchid"), ("search", "--semantic", "orchid"),
                     ("embed", "--rebuild-vectors")):
            with self.subTest(command=args[:2]):
                self.invoke(*args, status=2)
                self.assertEqual(self.snapshot(), before)

    def test_orphan_thread(self):
        self.check_reads("UPDATE threads SET account_id=999")

    def test_mixed_thread(self):
        self.check_reads("""UPDATE messages SET account_id=999,body_text='MIXED_BODY'
                            WHERE msg_pk=(SELECT max(msg_pk) FROM messages)""")


if __name__ == "__main__":
    os.umask(0o077)
    unittest.main(argv=[sys.argv[0]], verbosity=2)

# SPDX-License-Identifier: MIT
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from mailcrawl.cli import main


DEFAULT_APP = {"id": "mailcrawl", "enabled": True, "show_in_menu_bar": True,
               "auto_refresh_enabled": False, "share_enabled": False,
               "share_after_refresh": False, "preferred_refresh_action": "refresh",
               "preferred_share_action": "publish", "preferred_update_action": "update"}


class CrawlBarTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "private.toml"
        self.home = self.root / "archive dir"
        self.base = ["--json", "--config", str(self.config), "--home", str(self.home)]
        self.run_cli("init", "--account", "test", "--email", "a@example.com")
        self.config.write_text(self.config.read_text() + """
[crawlbar.test]
executor_account = "fixture-link"
executor_namespace = "tools.fixture"
""")

    def run_cli(self, *args, code=0):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(main([*self.base, *args]), code, err.getvalue() + out.getvalue())
        return json.loads(out.getvalue())

    def fake_crawlbar(self, root, entries, known, dev_status=0):
        config = root / ".crawlbar/config.json"
        config.parent.mkdir()
        config.write_text(json.dumps({"apps": [{"id": "other"}, *entries]}))
        binary = root / "mailcrawl"
        binary.touch(mode=0o700)
        fake = root / "crawlbar"
        fake.write_text(f'''#!/bin/sh
case "$1" in
  config) echo "$HOME/.crawlbar/config.json";;
  apps) cat "$HOME/apps.json";;
  dev) echo attempted > "$HOME/attempted"; exit {dev_status};;
  *) exit 2;;
esac
''')
        fake.chmod(0o700)
        (root / "apps.json").write_text(json.dumps(known))
        return config, binary

    def test_metadata_is_local_by_default(self):
        doc = self.run_cli("metadata", "--account", "test", "--json")
        self.assertEqual(doc["schema_version"], "crawlkit.control.v1")
        self.assertEqual(set(doc["commands"]), {"status", "doctor"})
        self.assertFalse(doc["status_requires_secrets"])
        self.assertNotIn("fixture-link", json.dumps(doc))
        self.assertNotIn("a@example.com", json.dumps(doc))
        self.assertFalse((self.root / ".crawlbar").exists())
        for action in ("status", "doctor"):
            argv = doc["commands"][action]["argv"]
            self.assertEqual(argv[0], "mailcrawl")
            self.assertIn(str(self.home), argv)
            self.assertEqual(self.run_cli(*argv[1:])["state"], "unknown")

    def test_search_only_by_request_and_arguments_stay_data(self):
        doc = self.run_cli("metadata", "--account", "test", "--enable-search")
        argv = doc["commands"]["search"]["argv"]
        self.assertEqual(self.run_cli(*argv[1:], "--enable-sync"), {"hits": []})
        self.assertNotIn("sync", doc["commands"])

    def test_sync_must_resume_the_existing_connection(self):
        args = ["metadata", "--account", "test", "--enable-sync"]
        self.run_cli(*args, code=2)
        with patch("mailcrawl.agentfetch._invoke", return_value={"structuredContent": {"threads": []}}) as invoke:
            self.run_cli("sync", "--account", "test", "--executor-account", "fixture-link",
                         "--executor-namespace", "tools.fixture", "--since", "100", "--until", "300")
            invoke.reset_mock()
            original = self.config.read_text()
            for wrong in ('email = "other@example.com"', ''):
                with self.subTest(wrong=wrong):
                    self.config.write_text(original.replace('email = "a@example.com"', wrong))
                    self.run_cli(*args, code=2)
            self.config.write_text(original)
            doc = self.run_cli(*args)
            self.assertNotIn("fixture-link", json.dumps(doc))
            argv = doc["commands"]["sync"]["argv"]
            self.assertTrue(doc["commands"]["sync"]["mutates"])
            invoke.assert_not_called()
            self.assertTrue(self.run_cli(*argv[1:])["ok"])
            self.assertEqual([c.args[1] for c in invoke.call_args_list], ["tools.fixture.search_threads"])
            invoke.reset_mock()
            self.config.write_text(self.config.read_text().replace("fixture-link", "different"))
            self.run_cli(*argv[1:], code=2)
            self.run_cli(*args, code=2)
            invoke.assert_not_called()

    def test_no_install_over_existing_manifest(self):
        target = self.root / ".crawlbar/apps/mailcrawl.json"
        target.parent.mkdir(parents=True)
        target.write_text("custom")
        executable = self.root / "mailcrawl"
        executable.touch(mode=0o700)
        with patch.dict(os.environ, HOME=str(self.root)), patch.object(sys, "argv", [str(executable)]):
            self.run_cli("crawlbar", "install", "--account", "test", code=2)
        self.assertEqual(target.read_text(), "custom")

    def test_install_with_unconfigured_built_in(self):
        for entries in ([], [DEFAULT_APP]):
            with self.subTest(entries=entries), tempfile.TemporaryDirectory() as home:
                root = Path(home)
                config, binary = self.fake_crawlbar(root, entries, [{"id": "mailcrawl", "built_in": True}])
                before = config.read_bytes()
                with patch.dict(os.environ, HOME=home, PATH=home + os.pathsep + "/bin"), \
                        patch.object(sys, "argv", [str(binary)]):
                    result = self.run_cli("crawlbar", "install", "--account", "test")
                self.assertEqual(result["manifest"], str(root / ".crawlbar/apps/mailcrawl.json"))
                self.assertTrue((root / "attempted").exists())
                self.assertEqual(config.read_bytes(), before)
                manifest = json.loads((root / ".crawlbar/apps/mailcrawl.json").read_text())
                self.assertEqual(manifest["capabilities"], ["status", "doctor"])

    def test_install_refuses_existing_or_customized_registration(self):
        cases = [([DEFAULT_APP], {}), ([DEFAULT_APP], {"built_in": False}),
                 ([], {}), ([], {"built_in": False}),
                 ([], {"built_in": 1}), ([DEFAULT_APP, DEFAULT_APP], {"built_in": True}),
                 *[([{**DEFAULT_APP, **change}], {"built_in": True}) for change in (
                     {"enabled": False}, {"show_in_menu_bar": False},
                     {"config_values": {"account": "other"}}, {"binary_path": "/tmp/custom"},
                     {"auto_refresh_enabled": True}, {"preferred_refresh_action": "sync"},
                     {"enabled": 1}, {"unknown_field": "preserve"})]]
        for entries, provenance in cases:
            with self.subTest(entries=entries, provenance=provenance), tempfile.TemporaryDirectory() as home:
                root = Path(home)
                config, binary = self.fake_crawlbar(root, entries, [{"id": "mailcrawl", **provenance}])
                before = config.read_bytes()
                with patch.dict(os.environ, HOME=home, PATH=home + os.pathsep + "/bin"), \
                        patch.object(sys, "argv", [str(binary)]):
                    self.run_cli("crawlbar", "install", "--account", "test", code=2)
                self.assertEqual(config.read_bytes(), before)
                self.assertFalse((root / "attempted").exists())
                self.assertFalse((root / ".crawlbar/apps/mailcrawl.json").exists())

    def test_bad_checkpoint_is_not_current(self):
        with closing(sqlite3.connect(self.home / "test.db")) as db, db:
            db.execute("INSERT INTO cursors SELECT account_id,'gmail-mcp-sync','{}',123 FROM accounts")
        self.assertEqual(self.run_cli("crawlbar", "status", "--account", "test", code=3)["error"],
                         "unsupported_schema")

    def test_registration_failure_removes_only_the_new_manifest(self):
        for entries, known in (([], []), ([DEFAULT_APP], [{"id": "mailcrawl", "built_in": True}])):
            with self.subTest(entries=entries), tempfile.TemporaryDirectory() as home:
                root = Path(home)
                config, binary = self.fake_crawlbar(root, entries, known, dev_status=1)
                before = config.read_bytes()
                with patch.dict(os.environ, HOME=home, PATH=home + os.pathsep + "/bin"), \
                        patch.object(sys, "argv", [str(binary)]):
                    self.run_cli("crawlbar", "install", "--account", "test", code=2)
                self.assertTrue((root / "attempted").exists())
                self.assertFalse((root / ".crawlbar/apps/mailcrawl.json").exists())
                self.assertEqual(config.read_bytes(), before)

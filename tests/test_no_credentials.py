# SPDX-License-Identifier: MIT
"""No provider or Executor credential reaches the archive or the output (ISA ISC-5, RULES R20)."""

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from mailcrawl.cli import main

ROOT = Path(__file__).resolve().parents[1]
FAKE = ROOT / "testdata" / "executor" / "fake-gmail-mcp"
NATIVE = ROOT / "testdata" / "fixtures" / "gog-export" / "native"
TAKEOUT = ROOT / "testdata" / "fixtures" / "mbox" / "takeout.mbox"
SECRETS = {
    "EXECUTOR_API_KEY": "exk_planted_9f3c1a7e5b2d4086",
    "EXECUTOR_TOKEN": "ext_planted_41d8a0c6e2f9b357",
    "GOG_ACCESS_TOKEN": "ya29.planted-gog-access-token-5c1e",
    "GOOGLE_OAUTH_ACCESS_TOKEN": "ya29.planted-google-oauth-7a3f",
    "GOOGLE_REFRESH_TOKEN": "1//planted-refresh-token-0b6d",
    "TYPESAFE_API_KEY": "tsk_planted_2e7f9a4c1b8d",
    "JEV_API_KEY": "jev_planted_6c3a1f8e2d9b",
}
BEARER = "planted-envelope-bearer-4b7c"
ENVELOPE = {
    "credential": {"access_token": "ya29.planted-envelope-access-3d9e", "refresh_token": "1//planted-envelope-refresh-8f2a"},
    "headers": {"Authorization": " ".join(("Bearer", BEARER))},
}
PLANTED = [*SECRETS.values(), "ya29.planted-envelope-access-3d9e", "1//planted-envelope-refresh-8f2a", BEARER]


class NoCredentialsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.config = Path(self.tmp.name) / "config.toml"
        self.out = io.StringIO()
        self.err = io.StringIO()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_planted_credentials_reach_neither_the_archive_nor_any_output(self) -> None:
        env = {**SECRETS, "FAKE_EXECUTOR_ENVELOPE_EXTRA": json.dumps(ENVELOPE)}
        with mock.patch.dict(os.environ, env):
            self._run(["init", "--account", "personal", "--email", "ada@example.com"])
            self._run(["import", "gog-export", "--account", "personal", "--dir", str(NATIVE)])
            self._run(["import", "mbox", str(TAKEOUT), "--alias", "personal"])
            self._run(["fetch", "--account", "personal", "--executor-account", "acc_synthetic", "--max", "5", "--executor", str(FAKE), "--executor-namespace", "tools.gmailmcp"])
            self._run(["search", "--account", "personal", "hello"])
            self._run(["stats", "--account", "personal"])
            listing = self._run(["threads", "--account", "personal", "--changed-since", "0"])
            for row in listing["threads"]:
                self._run(["thread", "--account", "personal", "--id", row["thread_key"].rsplit("/", 1)[1]], parse=False)
        self.assertGreater(len(listing["threads"]), 0)
        stored = [path for path in self.home.rglob("*") if path.is_file()]
        self.assertGreater(len(stored), 0)
        found = []
        for path in stored:
            data = path.read_bytes()
            found += [f"{path.name}: {secret}" for secret in PLANTED if secret.encode() in data]
        text = self.out.getvalue() + self.err.getvalue()
        found += [f"output: {secret}" for secret in PLANTED if secret in text]
        self.assertEqual(found, [])

    def test_a_failed_executor_answer_carrying_a_credential_does_not_print_it(self) -> None:
        for failure in ("answer", "exit"):
            with self.subTest(failure=failure):
                self._failed_fetch_prints_no_secret(failure)

    def _failed_fetch_prints_no_secret(self, failure: str) -> None:
        self.err = io.StringIO()
        env = {**SECRETS, "FAKE_EXECUTOR_ENVELOPE_EXTRA": json.dumps(ENVELOPE), "FAKE_EXECUTOR_FAIL": failure}
        buf = io.StringIO()
        with mock.patch.dict(os.environ, env):
            if not (self.home / "personal.db").exists():
                self._run(["init", "--account", "personal", "--email", "ada@example.com"])
            with redirect_stdout(buf), redirect_stderr(self.err):
                code = main(["--json", "--home", str(self.home), "--config", str(self.config), "fetch", "--account", "personal",
                             "--executor-account", "acc_synthetic", "--executor", str(FAKE), "--executor-namespace", "tools.gmailmcp"])
        self.assertNotEqual(code, 0)
        text = buf.getvalue() + self.err.getvalue()
        self.assertEqual([secret for secret in PLANTED if secret in text], [])

    def _run(self, args: list[str], parse: bool = True) -> dict:
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(self.err):
            code = main((["--json"] if parse else []) + ["--home", str(self.home), "--config", str(self.config), *args])
        self.out.write(buf.getvalue())
        self.assertIn(code, (0, 4), buf.getvalue())
        return json.loads(buf.getvalue()) if parse else {}


if __name__ == "__main__":
    unittest.main()

# SPDX-License-Identifier: MIT
"""The Knowledge reader feeds the Learn from Mail scripts the same thread `mailcrawl thread` reads (ISA ISC-23)."""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from mailcrawl.cli import main

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = ROOT / "testdata" / "contracts" / "knowledge-4db56b1"
READER = ROOT / "scripts" / "knowledge" / "mailcrawl-read.mjs"
TAKEOUT = ROOT / "testdata" / "fixtures" / "mbox" / "takeout.mbox"
ADDRESS = "ada@example.com"


@unittest.skipUnless(shutil.which("node"), "the Knowledge scripts run on node")
class KnowledgeReaderTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.home = self.dir / "home"
        self.config = self.dir / "config.toml"
        self._cli(["init", "--account", "personal", "--email", ADDRESS])
        self._cli(["import", "mbox", str(TAKEOUT), "--alias", "personal"])
        self.env = {
            **os.environ,
            "MAILCRAWL": f"{sys.executable} -m mailcrawl",
            "MAILCRAWL_HOME": str(self.home),
            "MAILCRAWL_CONFIG": str(self.config),
            "PYTHONPATH": str(ROOT),
        }

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_upstream_normalizer_writes_the_rows_mailcrawl_thread_writes_and_each_thread_snapshots(self) -> None:
        self.assertEqual(self._reader("check"), {"ok": True, "account": ADDRESS})
        listed = self.dir / "list.json"
        self._reader("list", "--after", "0", "--output", str(listed))
        ids = [thread["id"] for thread in json.loads(listed.read_text(encoding="utf-8"))["threads"]]
        self.assertGreater(len(ids), 0)
        out = self.dir / "threads"
        self._reader("threads", *[arg for thread_id in ids for arg in ("--id", thread_id)], "--output-dir", str(out))
        triage = self._node(UPSTREAM / "gmail-normalize.mjs", "triage", "--account", ADDRESS, "--output", "-", *[arg for thread_id in ids for arg in ("--input", str(out / f"{thread_id}.json"))])
        self.assertEqual(sorted(json.loads(line)["thread_id"] for line in triage.splitlines()), sorted(ids))
        for thread_id in ids:
            normalized = self._node(UPSTREAM / "gmail-normalize.mjs", "messages", "--account", ADDRESS, "--output", "-", "--input", str(out / f"{thread_id}.json"))
            self.assertEqual(normalized, self._rows(thread_id), thread_id)
            rows = self.dir / f"{thread_id}.jsonl"
            rows.write_text(normalized, encoding="utf-8")
            if not normalized:
                continue
            start = json.loads(normalized.splitlines()[0])["occurred_at"]
            self._node(
                UPSTREAM / "source-manifest.mjs", "snapshot", "--provider", "gmail", "--source-key", f"gmail:{ADDRESS}/{thread_id}",
                "--coverage-start", start, "--coverage-end", "2030-01-01T00:00:00Z", "--input", str(rows),
                "--output", str(self.dir / f"{thread_id}.manifest.jsonl"),
            )

    def test_list_keeps_only_threads_with_mail_at_or_after_the_cutoff(self) -> None:
        listed = self.dir / "list.json"
        self._reader("list", "--after", "4102444800", "--output", str(listed))
        self.assertEqual(json.loads(listed.read_text(encoding="utf-8"))["threads"], [])

    def test_an_unknown_thread_fails_with_a_problem_the_scribe_can_report(self) -> None:
        result = subprocess.run(
            ["node", str(READER), "threads", "--id", "abcdef123456", "--output-dir", str(self.dir / "t")],
            env=self.env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["problem"], "mailcrawl-error")

    def _reader(self, *args: str) -> dict:
        result = subprocess.run(["node", str(READER), *args], env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def _node(self, script: Path, *args: str) -> str:
        result = subprocess.run(["node", str(script), *args], env=self.env, capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def _rows(self, thread_id: str) -> str:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--home", str(self.home), "--config", str(self.config), "thread", "--account", "personal", "--id", thread_id])
        self.assertEqual(code, 0)
        return buf.getvalue()

    def _cli(self, args: list[str]) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--json", "--home", str(self.home), "--config", str(self.config), *args])
        self.assertEqual(code, 0, buf.getvalue())


if __name__ == "__main__":
    unittest.main()

# SPDX-License-Identifier: MIT
"""The Knowledge reader feeds the Learn from Mail scripts the same thread `mailcrawl thread` reads (ISA ISC-23)."""

import io
import json
import os
import sqlite3
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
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

    def test_strict_batch_is_complete_or_absent_and_never_overwrites(self) -> None:
        listed = self.dir / "list.json"
        self._reader("list", "--after", "0", "--output", str(listed))
        thread_id = json.loads(listed.read_text())["threads"][0]["id"]
        out = self.dir / "strict"
        self._reader("threads", "--strict", "--id", thread_id, "--output-dir", str(out))
        thread = json.loads((out / f"{thread_id}.json").read_text())
        self.assertEqual(json.loads((out / "batch.json").read_text()), {
            "account": ADDRESS, "completeness": "partial",
            "threads": [{"id": thread_id, "historyId": thread["historyId"]}],
        })
        before = (out / "batch.json").read_bytes()
        for ids, target in [([thread_id], out), ([thread_id, "abcdef123456"], self.dir / "failed"),
                            ([thread_id, thread_id], self.dir / "duplicate"),
                            (["x"], self.dir / "invalid"), ([f"{n:012x}" for n in range(11)], self.dir / "too-many")]:
            args = [arg for item in ids for arg in ("--id", item)]
            result = subprocess.run(["node", str(READER), "threads", "--strict", *args,
                                     "--output-dir", str(target)], env=self.env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(ADDRESS, result.stdout)
            if target != out:
                self.assertFalse(target.exists())
        self.assertEqual((out / "batch.json").read_bytes(), before)

    def test_strict_rejects_mixed_intake_even_when_the_selected_thread_started_as_an_export(self) -> None:
        with closing(sqlite3.connect(self.home / "personal.db")) as db, db:
            tid, pk = db.execute(
                "SELECT gmail_thread_id, max(msg_pk) FROM messages JOIN threads USING(thread_pk) "
                "GROUP BY thread_pk HAVING count(*) > 1"
            ).fetchone()
            db.execute("UPDATE messages SET door='agent-fetch' WHERE msg_pk=?", (pk,))
        out = self.dir / "mixed-intake"
        args = ["threads", "--id", tid, "--output-dir", str(out)]
        result = subprocess.run(["node", str(READER), *args, "--strict"], env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(out.exists())
        self._reader(*args)
        self.assertEqual(len(json.loads((out / f"{tid}.json").read_text())["messages"]), 2)

    def test_prepare_mail_uses_pinned_knowledge_scripts_and_cleans_failure(self) -> None:
        listed = self.dir / "list.json"
        self._reader("list", "--after", "0", "--output", str(listed))
        thread_id = json.loads(listed.read_text())["threads"][0]["id"]
        script = ROOT / "scripts" / "knowledge" / "prepare-mail.mjs"
        out = self.dir / "prepared"

        def run(scripts: Path, destination: Path):
            return subprocess.run(["node", str(script), "--scripts", str(scripts), "--account", "personal",
                                   "--id", thread_id, "--output-dir", str(destination)],
                                  env=self.env, capture_output=True, text=True)

        result = run(UPSTREAM, out)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        batch = json.loads((out / "batch.json").read_text())
        self.assertEqual(batch["threads"][0]["id"], thread_id)
        self.assertEqual(batch["completeness"], "partial")
        self.assertTrue(all(path.stat().st_mode & 0o077 == 0 for path in [out, *out.rglob("*")]))
        for name in ("triage.json", "messages.jsonl", "manifest.jsonl.gz", "snapshot.json"):
            self.assertTrue((out / "1" / name).is_file())
        self.assertEqual(json.loads((out / "1" / "triage.json").read_text())["thread_id"], thread_id)
        self.assertEqual(json.loads((out / "1" / "snapshot.json").read_text())["coverage"]["completeness"], "partial")
        failed = self.dir / "failed-prepare"
        self.assertEqual(run(self.dir / "missing", failed).returncode, 2)
        self.assertFalse(failed.exists())
        stub = self.dir / "stub-scripts"
        stub.mkdir()
        shutil.copy(UPSTREAM / "gmail-normalize.mjs", stub)
        (stub / "source-manifest.mjs").write_text("process.exit(0);\n")
        missing_manifest = self.dir / "missing-manifest"
        result = run(stub, missing_manifest)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["stage"], "snapshot")
        self.assertFalse(missing_manifest.exists())
        shutil.copy(UPSTREAM / "source-manifest.mjs", stub)
        (stub / "gmail-normalize.mjs").write_text(
            'if (process.argv[2] === "messages") process.argv[process.argv.indexOf("--account") + 1] = "other@example.com";\n'
            f'await import({json.dumps((UPSTREAM / "gmail-normalize.mjs").as_uri())});\n'
        )
        wrong_account = self.dir / "wrong-account"
        result = run(stub, wrong_account)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["stage"], "messages")
        self.assertNotIn("example.com", result.stdout + result.stderr)
        self.assertFalse(wrong_account.exists())
        (stub / "gmail-normalize.mjs").write_text(
            'import fs from "node:fs";\n'
            'const file = process.argv[process.argv.indexOf("--input") + 1];\n'
            'const thread = JSON.parse(fs.readFileSync(file));\n'
            'thread.messages[0].id = "f00dead";\n'
            'fs.writeFileSync(file, JSON.stringify(thread));\n'
            f'await import({json.dumps((UPSTREAM / "gmail-normalize.mjs").as_uri())});\n'
        )
        replaced = self.dir / "substituted-id"
        result = run(stub, replaced)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(json.loads(result.stdout)["stage"], "messages")
        self.assertFalse(replaced.exists())
        self.assertFalse(list(self.dir.glob(".mailcrawl-prepare-*")))
        self.assertEqual(run(UPSTREAM, out).returncode, 2)
        self.assertTrue((out / "batch.json").exists())

    def test_strict_cannot_list(self) -> None:
        output = self.dir / "list.json"
        result = subprocess.run(["node", str(READER), "list", "--strict", "--after", "0", "--output", str(output)],
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertFalse(output.exists())

    def test_strict_rejects_bad_thread_responses(self) -> None:
        fake = self.dir / "fake.py"
        fake.write_text("""import json, os, sys
if 'threads' in sys.argv:
 print(json.dumps({'ok': True, 'account': 'ada@example.com'}))
else:
 case = os.environ['FAKE_CASE']
 if case == 'older': sys.exit(4)
 data = {'id': 'abcdef123456', 'historyId': '1', 'messages': [{'id': '123456', 'threadId': 'abcdef123456'}]}
 if case == 'id': data['id'] = 'wrong'
 if case == 'history': data.pop('historyId')
 if case == 'blank_history': data['historyId'] = ' '
 if case == 'message_id': data['messages'][0].pop('id')
 if case == 'duplicate_message': data['messages'].append(data['messages'][0])
 if case == 'empty': data['messages'] = []
 if case == 'mixed': data['messages'][0]['threadId'] = 'bad'
 print(json.dumps(data))
""")
        for case in ("older", "id", "history", "blank_history", "message_id", "duplicate_message", "empty", "mixed"):
            out = self.dir / case
            env = {**self.env, "MAILCRAWL": f"{sys.executable} {fake}", "FAKE_CASE": case}
            result = subprocess.run(["node", str(READER), "threads", "--strict", "--id", "abcdef123456",
                                     "--output-dir", str(out)], env=env, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, case)
            self.assertFalse(out.exists())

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


class GmailFormatTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.config = Path(self.tmp.name) / "config.toml"
        self._run(["--json", "init", "--account", "personal", "--email", ADDRESS])
        self._run(["--json", "import", "mbox", str(TAKEOUT), "--alias", "personal"])

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_an_older_text_rule_on_a_draft_alone_does_not_warn_in_either_format(self) -> None:
        raw = sqlite3.connect(self.home / "personal.db")
        try:
            msg_pk, thread_id = raw.execute(
                "SELECT msg_pk, gmail_thread_id FROM messages JOIN threads USING (thread_pk) ORDER BY msg_pk LIMIT 1"
            ).fetchone()
            raw.execute("INSERT OR IGNORE INTO labels(account_id, gmail_label_id, name, kind, seen_at) VALUES (1, 'DRAFT', 'DRAFT', 'system', 0)")
            raw.execute("INSERT INTO message_labels(msg_pk, account_id, gmail_label_id, observed_at) VALUES (?, 1, 'DRAFT', 0)", (msg_pk,))
            raw.execute("UPDATE messages SET text_rule = 'older' WHERE msg_pk = ?", (msg_pk,))
            raw.commit()
        finally:
            raw.close()
        rows = self._run(["thread", "--account", "personal", "--id", thread_id])
        gmail = self._run(["thread", "--account", "personal", "--id", thread_id, "--format", "gmail"])
        self.assertEqual((rows, gmail), (0, 0))

    def test_threads_reports_an_unreadable_config_instead_of_a_missing_address(self) -> None:
        self.config.write_text("[accounts\n", encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = main(["--json", "--home", str(self.home), "--config", str(self.config), "threads", "--account", "personal", "--changed-since", "0"])
        self.assertNotEqual(code, 0)
        self.assertEqual(json.loads(buf.getvalue())["error"], "usage")

    def _run(self, args: list[str]) -> int:
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(io.StringIO()):
            code = main(["--home", str(self.home), "--config", str(self.config), *args])
        self.assertIn(code, (0, 4), buf.getvalue())
        return code


if __name__ == "__main__":
    unittest.main()

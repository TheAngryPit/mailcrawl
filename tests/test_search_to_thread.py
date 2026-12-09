# SPDX-License-Identifier: MIT
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from mailcrawl.cli import main

EXPORT = Path(__file__).resolve().parents[1] / "testdata" / "fixtures" / "gog-export" / "native"


class SearchToThreadTest(unittest.TestCase):
    def test_a_search_hit_names_the_thread_that_thread_reads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = ["--home", str(Path(tmp) / "a"), "--config", str(Path(tmp) / "c.toml"), "--json"]

            def run(*argv: str) -> tuple[int, str]:
                out = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                    code = main([*base, *argv])
                return code, out.getvalue()

            run("init", "--account", "personal", "--email", "ada@example.com")
            run("import", "gog-export", "--account", "personal", "--dir", str(EXPORT))
            code, out = run("search", "--account", "personal", "Boletim")
            self.assertEqual(code, 0)
            hit = json.loads(out)["hits"][0]
            code, rows = run("thread", "--account", "personal", "--id", hit["gmail_thread_id"])
            self.assertEqual(code, 0)
            ids = [json.loads(line)["id"] for line in rows.splitlines() if line.strip()]
            self.assertIn(f'{hit["gmail_thread_id"]}/{hit["gmail_message_id"]}', ids)


if __name__ == "__main__":
    unittest.main()

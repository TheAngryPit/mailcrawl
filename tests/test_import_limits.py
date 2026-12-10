# SPDX-License-Identifier: MIT
"""The operator can scale the per-import budgets for a large export."""
import contextlib
import json
import shutil
import tempfile
import unittest
from io import StringIO
from pathlib import Path

from mailcrawl import inputio
from mailcrawl.cli import main

BUDGETS = ("MAX_IMPORT_BYTES", "MAX_IMPORT_IMAGE_BYTES", "MAX_IMPORT_EXTRACT_BYTES", "MAX_IMPORT_RECORDS")


def _run(argv: list[str]) -> tuple[int, dict[str, object]]:
    out = StringIO()
    with contextlib.redirect_stdout(out):
        code = main(["--json", *argv])
    return code, json.loads(out.getvalue())


class ScaledLimitsTest(unittest.TestCase):
    def test_the_default_size_matches_the_shipped_budgets(self):
        shipped = {name: getattr(inputio, name) for name in BUDGETS}
        with inputio.scaled_import_limits(512):
            self.assertEqual({name: getattr(inputio, name) for name in BUDGETS}, shipped)

    def test_budgets_grow_together_and_come_back(self):
        shipped = {name: getattr(inputio, name) for name in BUDGETS}
        with inputio.scaled_import_limits(2048):
            self.assertEqual(inputio.MAX_IMPORT_BYTES, 2048 << 20)
            self.assertEqual(inputio.MAX_IMPORT_IMAGE_BYTES, 1024 << 20)
            self.assertEqual(inputio.MAX_IMPORT_EXTRACT_BYTES, 256 << 20)
            self.assertEqual(inputio.MAX_IMPORT_RECORDS, 400_000)
            self.assertEqual(inputio.MAX_RECORD_BYTES, 1 << 20)
        self.assertEqual({name: getattr(inputio, name) for name in BUDGETS}, shipped)
        with inputio.scaled_import_limits(None):
            self.assertEqual({name: getattr(inputio, name) for name in BUDGETS}, shipped)

    def test_a_failed_import_still_restores_the_budgets(self):
        shipped = inputio.MAX_IMPORT_BYTES
        with self.assertRaises(RuntimeError):
            with inputio.scaled_import_limits(64):
                raise RuntimeError
        self.assertEqual(inputio.MAX_IMPORT_BYTES, shipped)

    def test_a_size_outside_the_range_is_refused(self):
        for bad in (0, -1, 65537):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                with inputio.scaled_import_limits(bad):
                    pass


class ImportFlagTest(unittest.TestCase):
    def test_the_flag_decides_whether_a_large_mbox_is_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            line = "x" * 70 + "\n"
            mbox = root / "big.mbox"
            mbox.write_text(
                "From 1 Mon Jan 01 00:00:00 2024\n"
                "Message-ID: <big@example.com>\n"
                "From: ada@example.com\nTo: bob@example.com\nSubject: big\n"
                "Date: Mon, 1 Jan 2024 00:00:00 +0000\n\n" + line * 20_000,
                encoding="utf-8",
            )
            self.assertGreater(mbox.stat().st_size, 1 << 20)
            config = str(root / "config.toml")
            for name, mib, code, expect in (
                ("default", None, 0, None),
                ("small", "1", 2, "byte limit exceeded"),
                ("zero", "0", 2, "max-import-mib"),
            ):
                with self.subTest(name):
                    home = str(root / name)
                    init = ["--home", home, "--config", config]
                    self.assertEqual(_run([*init, "init", "--account", "personal", "--email", "ada@example.com"])[0], 0)
                    flag = [] if mib is None else ["--max-import-mib", mib]
                    got, doc = _run([*init, "import", "mbox", str(mbox), "--alias", "personal", *flag])
                    self.assertEqual(got, code)
                    if expect is None:
                        self.assertEqual(doc["n_new"], 1)
                    else:
                        self.assertIn(expect, str(doc["detail"]))


ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT / "testdata" / "fixtures" / "gog-export" / "native"
TAXONOMY = ROOT / "testdata" / "catalogue" / "taxonomy.synthetic.json"
OLD_DEFAULT_MIB = 512


def _init(root: Path, name: str) -> list[str]:
    home = str(root / name)
    base = ["--home", home, "--config", str(root / "config.toml")]
    code, _ = _run([*base, "init", "--account", "personal", "--email", "ada@example.com"])
    assert code == 0
    return base


def _write_mbox(path: Path, messages: int, body_mib: int) -> None:
    line = b"x" * 999_999 + b"\n"
    lines = (body_mib << 20) // len(line) + 1
    with path.open("wb") as out:
        for n in range(1, messages + 1):
            out.write(
                f"From {n}@xxx Mon Jan 01 00:00:00 2024\n"
                f"Message-ID: <auto{n}@example.com>\n"
                "From: ada@example.com\nTo: bob@example.com\nSubject: big\n"
                "Date: Mon, 1 Jan 2024 00:00:00 +0000\n\n".encode()
            )
            for _ in range(lines):
                out.write(line)
            out.write(b"\n")


class BudgetFromExportTest(unittest.TestCase):
    def test_a_takeout_over_the_old_default_imports_without_the_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mbox = root / "big.mbox"
            _write_mbox(mbox, messages=2, body_mib=0)
            with mbox.open("r+b") as out:
                out.seek(0, 2)
                out.truncate(out.tell() + ((OLD_DEFAULT_MIB + 8) << 20))
            self.assertGreater(mbox.stat().st_size, OLD_DEFAULT_MIB << 20)
            code, doc = _run([*_init(root, "big"), "import", "mbox", str(mbox), "--alias", "personal"])
            self.assertEqual(code, 0, doc)
            self.assertEqual((doc["n_new"], doc["n_refused"], doc["n_error"]), (1, 1, 0))
            self.assertGreaterEqual(doc["max_import_mib"], mbox.stat().st_size >> 20)
            self.assertLessEqual(doc["max_import_mib"], inputio.MAX_IMPORT_MIB)

    def test_a_small_export_keeps_the_default_budget_and_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mbox = root / "small.mbox"
            _write_mbox(mbox, messages=1, body_mib=1)
            code, doc = _run([*_init(root, "small"), "import", "mbox", str(mbox), "--alias", "personal"])
            self.assertEqual(code, 0, doc)
            self.assertEqual(doc["max_import_mib"], OLD_DEFAULT_MIB)

    def test_a_19_gb_gog_export_lands_on_the_largest_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            export = root / "export"
            shutil.copytree(NATIVE, export)
            with (export / "attachments.bin").open("wb") as pad:
                pad.truncate(19_000_000_000)
            base = _init(root, "gog")
            code, doc = _run([*base, "import", "gog-export", "--account", "personal", "--dir", str(export), "--taxonomy", str(TAXONOMY)])
            self.assertEqual(code, 0, doc)
            self.assertEqual(doc["n_new"], 3)
            self.assertEqual(doc["max_import_mib"], inputio.MAX_IMPORT_MIB)

    def test_the_flag_still_decides_the_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            export = root / "export"
            shutil.copytree(NATIVE, export)
            with (export / "attachments.bin").open("wb") as pad:
                pad.truncate(19_000_000_000)
            base = _init(root, "flag")
            code, doc = _run([*base, "import", "gog-export", "--account", "personal", "--dir", str(export), "--taxonomy", str(TAXONOMY), "--max-import-mib", "2048"])
            self.assertEqual(code, 0, doc)
            self.assertEqual(doc["max_import_mib"], 2048)


if __name__ == "__main__":
    unittest.main()

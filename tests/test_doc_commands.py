# SPDX-License-Identifier: MIT
from __future__ import annotations

import contextlib
import io
import re
import shlex
import unittest
from pathlib import Path

from mailcrawl.cli import _parser

ROOT = Path(__file__).resolve().parents[1]
DOCS = [ROOT / "README.md", ROOT / ".agents" / "skills" / "mailcrawl" / "SKILL.md"]
FENCE = re.compile(r"^```bash\n(.*?)^```$", re.M | re.S)


def doc_commands(path: Path) -> list[list[str]]:
    commands = []
    for block in FENCE.findall(path.read_text(encoding="utf-8")):
        for line in block.splitlines():
            words = shlex.split(line, comments=True)
            if words and words[0] == "mailcrawl":
                commands.append(words[1:])
    return commands


class DocCommandsTest(unittest.TestCase):
    def test_every_documented_command_parses(self) -> None:
        for path in DOCS:
            commands = doc_commands(path)
            self.assertGreaterEqual(len(commands), 5, path.name)
            for argv in commands:
                with self.subTest(doc=path.name, argv=argv):
                    with contextlib.redirect_stderr(io.StringIO()) as err:
                        try:
                            _parser().parse_args(argv)
                        except SystemExit:
                            self.fail(f"{path.name}: mailcrawl {' '.join(argv)}: {err.getvalue().strip()}")


if __name__ == "__main__":
    unittest.main()

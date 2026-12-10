# SPDX-License-Identifier: MIT
"""Account aliases and on-disk locations."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path

ALIAS = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")


class UsageError(Exception):
    """The command line or config is not usable."""


def canonical_alias(alias: str) -> str:
    key = alias.strip().lower()
    if key == "pessoal":
        key = "personal"
    if not ALIAS.fullmatch(key):
        raise UsageError(
            f"account alias {alias!r} must be 1 to 32 letters, digits, _ or -, starting with a letter or digit"
        )
    return key


PROTECTED_NAME = "db-v2"


def refuse_protected_path(path: Path) -> None:
    for candidate in (path, path.resolve()):
        if any(PROTECTED_NAME in part.lower() for part in candidate.parts):
            raise UsageError(f"refusing a path that includes {PROTECTED_NAME}")


def names_file(named: Iterable[object], path: Path) -> bool:
    for value in named:
        try:
            if isinstance(value, str) and os.path.samefile(value, path):
                return True
        except OSError:
            return True
    return False


def data_dir(home_flag: str | None) -> Path:
    if home_flag:
        path = Path(home_flag)
    else:
        env = os.environ.get("MAILCRAWL_HOME")
        path = Path(env) if env else Path.home() / ".local" / "share" / "mailcrawl"
    refuse_protected_path(path)
    return path


def config_path(config_flag: str | None) -> Path:
    if config_flag:
        return Path(config_flag)
    return Path.home() / ".config" / "mailcrawl" / "config.toml"


def ensure_private_directory(directory: Path) -> None:
    """Create a directory as 0700. A directory that already exists keeps its mode."""
    created = not directory.exists()
    directory.mkdir(parents=True, exist_ok=True)
    if created:
        os.chmod(directory, 0o700)

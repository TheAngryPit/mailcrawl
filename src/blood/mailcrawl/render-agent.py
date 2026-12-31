#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Render an opt-in launchd job to stdout. Never install or load it."""
import argparse
import plistlib
from pathlib import Path
import re
import sys


def job(root, account, connection, namespace):
    if not root.is_absolute() or root.name != ".mailcrawl-native" or root.resolve(strict=True) != root:
        raise ValueError("Use the absolute, canonical profile directory")
    if root.stat().st_mode & 0o077 or not root.is_dir():
        raise ValueError("The profile must be private")
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", account):
        raise ValueError("Invalid account alias")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", connection):
        raise ValueError("Invalid connection alias")
    if not re.fullmatch(r"tools(?:\.[a-z][a-z0-9_-]{0,63}){1,6}", namespace) or namespace.startswith("tools.google.api.gmail"):
        raise ValueError("Use an Executor MCP namespace")
    config = root / "archive/config.toml" if (root / "archive/.migration").is_file() else root / "settings.toml"
    return {
        "Label": f"local.mailcrawl-blood.sync.{account}",
        "ProgramArguments": [
            str(root / "bin/mailcrawl"), "--json", "--home", str(root / "archive"),
            "--config", str(config), "sync", "--account", account,
            "--executor", str(root / "bin/executor"), "--executor-account", connection,
            "--executor-namespace", namespace,
        ],
        "EnvironmentVariables": {"HOME": str(root / "home"), "PATH": "/usr/bin:/bin"},
        "WorkingDirectory": str(root),
        "ProcessType": "Background",
        "StartInterval": 900,
        "Umask": 0o077,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", type=Path)
    parser.add_argument("account")
    parser.add_argument("connection")
    parser.add_argument("namespace")
    args = parser.parse_args()
    plistlib.dump(job(args.profile, args.account, args.connection, args.namespace), sys.stdout.buffer)

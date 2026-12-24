# SPDX-License-Identifier: MIT
"""Register the installed MailCrawl binary through CrawlBar's own CLI."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from mailcrawl.paths import UsageError, ensure_private_directory


_DEFAULT_APP = {
    "id": "mailcrawl", "enabled": True, "show_in_menu_bar": True,
    "auto_refresh_enabled": False, "share_enabled": False, "share_after_refresh": False,
    "preferred_refresh_action": "refresh", "preferred_share_action": "publish",
    "preferred_update_action": "update",
}


def _crawlbar(*args: str) -> str:
    try:
        return subprocess.run(["crawlbar", *args], check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise UsageError("CrawlBar command failed. Check crawlbar --version and crawlbar config validate") from exc


def install(doc: dict) -> dict:
    root = Path.home() / ".crawlbar"
    target = root / "apps" / "mailcrawl.json"
    executable = Path(sys.argv[0]).absolute()
    if executable.name != "mailcrawl" or not os.access(executable, os.X_OK):
        raise UsageError("run the installed mailcrawl command to register it")
    try:
        if root.is_symlink() or target.parent.is_symlink() or target.is_symlink() or target.exists():
            raise UsageError("refusing to replace an existing CrawlBar manifest or follow a symlink")
        config = Path(_crawlbar("config", "path"))
        if config.resolve() != (root / "config.json").resolve() or config.is_symlink():
            raise UsageError("CrawlBar and MailCrawl must use the same local home")
        configured = []
        if config.exists():
            existing = json.loads(config.read_text(encoding="utf-8"))
            directories = existing.get("manifest_directories") or ["~/.crawlbar/apps"]
            if not any(Path(d).expanduser().resolve() == target.parent.resolve() for d in directories):
                raise UsageError("CrawlBar does not scan the default manifest directory")
            configured = [app for app in existing["apps"] if app["id"] == "mailcrawl"]
        known = [app for app in json.loads(_crawlbar("apps", "--json")) if app["id"] == "mailcrawl"]
        built_in = len(known) == 1 and known[0].get("built_in") is True
        default = (len(configured) == 1 and configured[0].keys() == _DEFAULT_APP.keys()
                   and all(type(configured[0][key]) is type(value) and configured[0][key] == value
                           for key, value in _DEFAULT_APP.items()))
        if configured and not (built_in and default):
            raise UsageError("MailCrawl already has a CrawlBar configuration")
        if known and not built_in:
            raise UsageError("CrawlBar already knows a MailCrawl installation")
        ensure_private_directory(root)
        ensure_private_directory(target.parent)
        with tempfile.NamedTemporaryFile(dir=target.parent, mode="w", encoding="utf-8") as file:
            json.dump(doc, file, indent=2)
            file.flush()
            os.link(file.name, target)
            try:
                _crawlbar("dev", "register", "--app", "mailcrawl", "--binary", str(executable), "--json")
            except UsageError:
                if target.samefile(file.name):
                    target.unlink()
                raise
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise UsageError("could not safely register the CrawlBar manifest") from exc
    return {"ok": True, "manifest": str(target), "capabilities": doc["capabilities"]}

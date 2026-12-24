#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the installed wheel and CrawlBar with an isolated home and a fake Executor."""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

FIXTURE = Path(__file__).resolve().parents[1] / "testdata" / "fixtures" / "mbox" / "takeout.mbox"


def check(home: Path) -> None:
    env = {"HOME": str(home), "CFFIXED_USER_HOME": str(home),
           "PATH": f"{home}:/usr/bin:/bin", "LC_ALL": "C"}
    for binary in ("mailcrawl", "crawlbar"):
        path = shutil.which(binary)
        if not path:
            raise SystemExit(f"Install {binary} first")
        env["PATH"] += os.pathsep + str(Path(path).absolute().parent)

    def cli(*args, expect=0):
        result = subprocess.run(args, cwd=home, env=env, text=True, capture_output=True, timeout=30)
        if result.returncode != expect:
            raise RuntimeError(f"{args[:2]} exited {result.returncode}: {result.stderr[:200]}")
        return result.stdout.strip()

    config = home / ".crawlbar" / "config.json"
    if Path(cli("crawlbar", "config", "path")).resolve() != config.resolve():
        raise SystemExit("CrawlBar did not select the isolated home")
    fake = home / "executor"
    fake.write_text("""#!/bin/sh
set -eu
[ "$1" = call ] && [ "$2" = tools.fixture.search_threads ] || exit 3
printf '%s\\n' "$2" >> "$HOME/calls"
echo '{"execution":{"ok":true,"value":{"ok":true,"value":{"structuredContent":{"threads":[]}}}}}'
""")
    fake.chmod(0o700)
    scope = ["--account", "sample"]
    cli("mailcrawl", "init", *scope, "--email", "sample@example.com")
    cli("mailcrawl", "import", "mbox", str(FIXTURE), *scope)
    cfg = home / ".config/mailcrawl/config.toml"
    with cfg.open("a") as out:
        out.write('\n[crawlbar.sample]\nexecutor_namespace = "tools.fixture"\nexecutor_account = "fixture-link"\n')
    cli("mailcrawl", "sync", *scope, "--since", "100", "--until", "300",
        "--executor-namespace", "tools.fixture", "--executor-account", "fixture-link")
    calls = home / "calls"
    assert calls.read_text().splitlines() == ["tools.fixture.search_threads"]
    archive = home / ".local/share/mailcrawl/sample.db"
    before = archive.read_bytes()
    install = ["mailcrawl", "crawlbar", "install", *scope, "--enable-search", "--enable-sync"]
    cli(*install)
    manifest = home / ".crawlbar/apps/mailcrawl.json"
    assert manifest.stat().st_mode & 0o777 == 0o600
    assert "fixture-link" not in manifest.read_text()
    original = config.read_bytes(), manifest.read_bytes()
    cli(*install, expect=2)
    assert original == (config.read_bytes(), manifest.read_bytes())
    app, = [a for a in json.loads(config.read_bytes())["apps"] if a["id"] == "mailcrawl"]
    assert app["enabled"] and app["show_in_menu_bar"] and not app["auto_refresh_enabled"] and not app["share_enabled"]

    def action(name, *extra):
        return json.loads(cli("crawlbar", name, "--app", "mailcrawl", "--json", *extra))

    status, = action("status")
    assert status["state"] == "stale" and [c["value"] for c in status["counts"]] == [5, 3]
    assert "example.com" not in json.dumps(status)
    assert action("doctor")["exitCode"] == 0
    query, = action("query", "--", "mboxtoken")
    assert len(json.loads(query["stdout"])["hits"]) == 1
    assert before == archive.read_bytes()
    assert len(calls.read_text().splitlines()) == 1
    assert action("refresh")["exitCode"] == 0
    assert calls.read_text().splitlines() == ["tools.fixture.search_threads"] * 2
    current, = action("status")
    assert current["state"] == "current" and current["last_sync_at"] != status["last_sync_at"]
    print("CrawlBar registration, private counts, doctor, search, manual refresh and conflict checks passed.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to enable checks")
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp).resolve())

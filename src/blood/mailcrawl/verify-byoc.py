"""Verify the setup journey without a network connection or an existing mailbox."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

binary = Path(sys.argv[1]).resolve(strict=True)
os.umask(0o077)
with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp:
    root = Path(tmp) / ".mailcrawl-native"
    home = root / "home"
    home.mkdir(parents=True)
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "TMPDIR": str(home)}

    def run(*args, fail=False, prefix=()):
        result = subprocess.run([binary, "--json", *prefix, "setup", *args], cwd=root, env=env,
                                capture_output=True, timeout=8)
        assert result.returncode >= 0 and bool(result.returncode) == fail, (args, result.stderr[:160], result.stdout[:160])
        assert b"secret-marker" not in result.stdout + result.stderr and b"owner@example.com" not in result.stderr
        return None if fail else json.loads(result.stdout)

    run("--provider", "microsoft", prefix=("--account", "other"), fail=True)
    assert run()["mode"] == "plan"
    for name in ("google","microsoft","imap","executor","composio"):
        plan = run("--provider", name)
        assert plan["provider"] == name and plan["steps"] and plan["mode"] == "plan"
    bundled = run("--provider","microsoft")["bundled_client"]
    assert type(bundled) is bool and not run("--provider","google")["bundled_client"]
    assert list(root.iterdir()) == [home] and not list(home.iterdir())
    (root / "bin").mkdir()
    helper = root / "bin/mailcrawl-gmail"
    helper.write_text("""#!/bin/sh
case "$4" in
  public:*) [ "$2" = microsoft ] || exit 1; echo public >> "$HOME/clients";;
  /*) echo file >> "$HOME/clients";;
  *) exit 1;;
esac
echo attempted >> "$HOME/attempts"
[ "$1" = verify ] && [ "$3" = owner@example.com ] && [ "$#" = 4 ] || exit 1
case "$2" in google|microsoft|imap) ;; *) exit 1;; esac
if [ -e "$HOME/reject" ]; then echo secret-marker >&2; exit 1; fi
if [ -e "$HOME/empty" ]; then exit 0; fi
echo 'Verified. No local grant saved.'
""")
    helper.chmod(0o700)
    config = root / "test.json"
    config.write_text('{"client_id":"synthetic"}')
    opts = ["--email","owner@example.com","--client-file",config]
    run("--provider","google",*opts,fail=True)
    run("--provider","microsoft","--provider","google",*opts,"--verify",fail=True)
    for name in ("executor","composio","other"):
        run("--provider",name,*opts,"--verify",fail=True)
    run("--provider","microsoft","--verify",fail=True)
    run("--provider","microsoft","--email","bad", "--client-file",config,"--verify",fail=True)
    config.chmod(0o644)
    run("--provider","microsoft",*opts,"--verify",fail=True)
    config.chmod(0o600)
    assert not list(home.iterdir())
    for name in ("google","microsoft","imap"):
        outcome = run("--provider",name,*opts,"--verify")
        assert outcome["provider"] == name and outcome["mode"] == "verify"
        assert not outcome["saved"] and not outcome["sync_started"]
        assert outcome["check"] == ("folder_access" if name == "imap" else "mailbox_identity")
    for provider in ("google","imap","microsoft"):
        run("--provider",provider,"--verify","--email","owner@example.com",fail=provider!="microsoft" or not bundled)
    assert (home/"clients").read_text().splitlines() == ["file"]*3 + (["public"] if bundled else [])
    for marker in ("reject","empty"):
        (home/marker).touch()
        run("--provider","microsoft",*opts,"--verify",fail=True)
        (home/marker).unlink()
    assert len((home/"attempts").read_text().splitlines()) == 5 + int(bundled)
    assert {p.name for p in root.iterdir()} == {"bin","home","test.json"}
    print("PASS offline plans, explicit verify, identity refusal, no archive or connection changes")

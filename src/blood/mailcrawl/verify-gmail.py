"""Check the real CLI against a local, synthetic, read-only MCP fixture."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

os.umask(0o077)
binary = Path(sys.argv[1]).resolve(strict=True)
node = Path(shutil.which("node")).resolve(strict=True)
fixture = Path(__file__).with_name("executor-fixture.ts").resolve()
for provider in ("google", "composio"):
    with tempfile.TemporaryDirectory(dir="/private/tmp") as tmp:
        root = Path(tmp) / ".mailcrawl-native"
        home = root / "home"
        home.mkdir(parents=True)
        (root / "bin").mkdir()
        helper = root / "bin/mailcrawl-gmail"
        config = home / "fixture.json"
        config.write_text("{}")
        helper.write_text(f"""#!{sys.executable}
import json,subprocess,sys
assert sys.argv[2] == {provider!r} or sys.argv[1] == "login"
if sys.argv[1] == "login":
    assert sys.argv[2:] == ["owner@example.com",{str(config)!r}]
    sys.exit(0)
_,_,email,account,method,raw=sys.argv[1:]
assert email=="owner@example.com" and account==("ca_fixture" if sys.argv[2]=="composio" else "")
args=json.dumps(dict(accountId="example-fixture",input=json.loads(raw)))
result=subprocess.check_output([{str(node)!r},{str(fixture)!r},"call","tools.example_mail."+method,"--input",args])
print(json.dumps(json.loads(result)["execution"]["value"]["value"]))
""")
        helper.chmod(0o700)
        def run(*args, fail=False):
            result = subprocess.run([binary, "--home", root/"archive", "--config", root/"settings.toml", "--json",
                                     *args, "--account", "personal"], cwd=root, env={"HOME":str(home),"PATH":"/usr/bin:/bin","TMPDIR":str(home)},
                                    capture_output=True, timeout=30)
            assert result.returncode >= 0 and bool(result.returncode) == fail, (args,result.stdout[:250],result.stderr[:250])
            return None if fail else json.loads(result.stdout)
        assert run("init","--email","owner@example.com")["ok"]
        if provider == "google":
            assert run("connect","--client-file",config)["scope"] == "gmail.readonly"
        extras = [] if provider=="google" else ["--provider","composio","--composio-account","ca_fixture"]
        (home/"phase").write_text("empty")
        assert run("sync",*extras,"--since","100","--until","200")["through"] == 200
        (home/"phase").write_text("partial")
        run("sync",*extras,"--until","300",fail=True)
        (home/"phase").write_text("ok")
        assert run("sync",*extras,"--until","300")["n_new"] == 2
        before = (home/"calls").read_text()
        other = [] if extras else ["--provider","composio","--composio-account","ca_fixture"]
        run("sync",*other,"--until","400",fail=True)
        run("sync","--provider","google","--executor-account","fixture","--until","400",fail=True)
        assert (home/"calls").read_text() == before
        print("PASS", provider, "empty, partial, recovery, two messages, isolated cursor")

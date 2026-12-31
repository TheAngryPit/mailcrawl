"""Black-box transfer from the Python CLI using only the generated small cedar PST."""
import hashlib
import json
import os
import plistlib
from pathlib import Path
import shutil
import signal
import sqlite3
from contextlib import closing
import subprocess
import sys
import tempfile
import time

if not __debug__:
    raise SystemExit("Keep assertions enabled")
binary, legacy, fixture = (Path(s).resolve(strict=True) for s in sys.argv[1:])
node = Path(shutil.which("node")).resolve(strict=True)
os.umask(0o077)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="native-transfer.") as tmp:
    root = Path(tmp) / ".mailcrawl-native"
    source = Path(tmp) / "python" / ".mailcrawl-native" / "legacy"
    home = root / "home"
    for folder in (root, source, home):
        folder.mkdir(parents=True)
    target = root / "archive"
    db = target / "personal.db"
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "TMPDIR": str(home)}

    def run(*cmd, reject=False):
        result = subprocess.run(cmd, env=env, cwd=home, capture_output=True, timeout=30)
        if reject:
            assert result.returncode == 2, result
            return
        assert result.returncode == 0, result
        return json.loads(result.stdout)

    def cli(*args, old=False, account="personal"):
        exe, folder = (legacy, source) if old else (binary, target)
        return run(exe, "--json", "--home", folder, "--config", folder / "config.toml",
                   *args, "--account", account)

    adapter = root / "executor.ts"
    adapter.write_text("#!" + str(node) + "\n" + Path(__file__).with_name("executor-fixture.ts").read_text())
    adapter.chmod(0o700)
    (home / "phase").write_text("mixed")
    sync = ["sync", "--executor", adapter, "--executor-account", "example-fixture",
            "--executor-namespace", "tools.example_mail"]
    for alias in ("personal", "work"):
        cli("init", "--email", alias + "@example.com", old=True, account=alias)
    mbox = source / "start.mbox"
    mbox.write_text("""From 1501@example.com Thu Jan 02 10:00:00 +0000 2020
X-GM-THRID: 1501
From: Sender <sender@example.com>
To: Owner <personal@example.com>
Subject: Orchard
Message-ID: <apple@example.com>
Date: Thu, 02 Jan 2020 10:00:00 +0000 2020
Content-Type: text/plain; charset=UTF-8

Cedar apple.

""")
    cli("import", "mbox", mbox, old=True)
    cli(*sync, "--since", "100", "--until", "300", old=True)
    raw, = (source / "personal.raw").glob("*.eml")
    config = source / "config.toml"
    original = {p: digest(p) for p in (config, mbox, raw, *source.glob("*.db"))}
    migrate = [binary, "migrate-profile", source, config, source, target, "personal", "work"]
    stage = root / "archive.building"
    saved = raw.read_bytes()
    raw.write_bytes(saved + b"bad")
    run(*migrate, reject=True)
    assert stage.is_dir() and not target.exists()
    raw.write_bytes(saved)
    run(*migrate[:-1], reject=True)
    assert not (stage / "personal.db").exists()
    with subprocess.Popen(migrate, env=env, cwd=home, stdout=subprocess.PIPE) as proc:
        deadline = time.monotonic() + 10
        while not (stage / "personal.db").exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.0001)
        proc.kill()
        assert proc.wait(timeout=5) == -signal.SIGKILL
    assert (stage / "personal.db").exists() and not target.exists()
    assert run(*migrate)["accounts"] == 2
    assert not stage.exists() and all(digest(p) == sha for p, sha in original.items())
    assert config.read_bytes() == (target / "config.toml").read_bytes()
    run(*migrate, reject=True)
    job = plistlib.loads(subprocess.check_output([
        sys.executable, Path(__file__).with_name("render-agent.py"), root,
        "personal", "example-fixture", "tools.example_mail"], env=env))
    argv = job["ProgramArguments"]
    assert argv[argv.index("--config") + 1] == str(target / "config.toml")
    assert not cli("search", "apple", account="work")["hits"]
    assert len(cli("search", "apple")["hits"]) == 1
    calls = home / "calls"
    before = calls.read_text().count("get_message")
    result = cli(*sync, "--until", "400")
    assert result["through"] == 400 and result["n_new"] == 0 and result["n_existing"] == 2
    assert calls.read_text().count("get_message") == before
    print("PASS two accounts, corrupt RAW refused, interrupted transfer retried, cursor 300 -> 400")

    def mcr(action, *args, **kwargs):
        return run(binary, "mcr2", action, db, *map(str, args), **kwargs)

    card = mcr("open", "Williams")
    part, = card["attachments"]
    out = root / "part"
    mcr("read", card["item"], part["seq"], part["key"], out)
    assert out.read_bytes() == b"abcd"
    expected = json.loads(Path(str(fixture) + ".expected.json").read_text())
    assert digest(fixture) == expected["pst_sha256"]
    records = {row["subject"]: row for row in expected["messages"]}
    pst = root / "sample.pst"
    shutil.copyfile(fixture, pst)
    pack = [binary, "pst", "pack", db, pst]
    report = run(*pack)
    assert report["messages"] == 9 and report == run(*pack)
    pst.unlink()
    hits = mcr("search", "lantern")["hits"]
    assert len(hits) == len(cli("search", "lantern")["hits"]) == 9
    sizes = []
    for hit in hits:
        mail = mcr("show", hit["item"])
        row = records.pop(mail["subject"])
        assert mail["stored"] and row["body"] == mail["body"]
        assert [f["digest"] for f in mail["pst_files"]] == [a["sha256"] for a in row["attachments"]]
        for file in mail["pst_files"]:
            dest = root / ("file" + str(len(sizes)))
            mcr("file", hit["item"], file["seq"], "0"*64, dest, reject=True)
            assert not dest.exists()
            mcr("file", hit["item"], file["seq"], file["digest"], dest)
            assert digest(dest) == file["digest"]
            sizes.append(dest.stat().st_size)
    assert not records and sorted(sizes) == [0, 65536, 65536]
    print("PASS PST replay, 9 searchable messages, 3 verified files without source PST")
    assert not run(binary, "rollback-profile", target)["active"]
    assert not target.exists() and len(cli("search", "apple", old=True)["hits"]) == 1
    run(*migrate, reject=True)
    run(binary, "mcr2", "search", root / "archive.rollback/personal.db", "apple", reject=True)
    assert run(binary, "resume-profile", target)["active"]
    assert mcr("open", "Williams") == card and len(mcr("search", "lantern")["hits"]) == 9
    print("PASS rollback, legacy search and native resume")

    # This additional rehearsal acts only on the synthetic legacy account.
    old_db = source / "personal.db"
    with closing(sqlite3.connect(old_db)) as conn:
        ids = conn.execute("select raw_sha256 from messages order by msg_pk").fetchall()
        cursor = conn.execute("select stream,value from cursors order by stream").fetchall()
        assert len(ids) == 3
    raw.write_bytes(saved + b"bad")
    run(binary, "mcr2", "show", old_db, ids[0][0], reject=True)
    with closing(sqlite3.connect(old_db)) as conn:
        assert not conn.execute("select 1 from sqlite_schema where name in ('items','chunks')").fetchone()
    raw.write_bytes(saved)
    for (key,) in ids:
        restored = source.parent / (key + ".restored")
        run(binary, "mcr2", "restore", old_db, key, restored)
        assert digest(restored) == key
    with closing(sqlite3.connect(old_db)) as conn:
        assert cursor == conn.execute("select stream,value from cursors order by stream").fetchall()
    assert digest(config) == original[config] and digest(source / "work.db") == original[source / "work.db"]
    print("PASS automatic first access, bad RAW rollback, MBOX, RAW and FULL_CONTENT digests, cursor and peer account")

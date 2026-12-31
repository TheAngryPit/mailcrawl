# SPDX-License-Identifier: MIT
"""Exercise the read-only Executor boundary against one unchanged native executable."""
import json, hashlib, os, shutil, sqlite3, subprocess, sys, tempfile
from contextlib import closing
from pathlib import Path

if not __debug__:
    raise SystemExit("Keep assertions enabled")

exe = Path(sys.argv[1]).resolve(strict=True)
fixture = Path(__file__).with_name("executor-fixture.ts")
node = Path(shutil.which("node")).resolve(strict=True)
assert " " not in str(node) and str(node).startswith("/")
identity = hashlib.sha256(exe.read_bytes()).hexdigest()
os.umask(0o077)
with tempfile.TemporaryDirectory(dir="/private/tmp",prefix="native-executor.") as tmp:
    root = Path(tmp) / ".mailcrawl-native"
    root.mkdir()
    home = root / "home"
    home.mkdir()
    db = root / "archive/personal.db"
    prefix = [exe,"--home",db.parent,"--config",root/"settings.toml","--json"]
    env = {"HOME":str(home),"PATH":"/usr/bin:/bin","TMPDIR":str(home)}
    def run(*argv, fail=False):
        result=subprocess.run([*prefix,*argv,"--account","personal"],env=env,cwd=root,
                              capture_output=True,text=True,timeout=20)
        if (result.returncode != 0) != fail or result.returncode < 0:
            print(result.returncode, result.stdout[:350], result.stderr[:350])
            print((home/"calls").read_text()[-361:] if (home/"calls").is_file() else "no calls")
            raise AssertionError(argv[0])
        if fail:
            return result.returncode
        return json.loads(result.stdout)
    def state():
        with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
            assert conn.execute("pragma integrity_check").fetchone()==("ok",)
            assert not conn.execute("pragma foreign_key_check").fetchall()
            counts = tuple(conn.execute("select count(*) from "+name).fetchone()[0] for name in ("messages","threads"))
            cursor = conn.execute("select value from cursors where stream='gmail-mcp-sync'").fetchone()
            return counts, cursor and json.loads(cursor[0])
    assert run("init","--email","owner@example.com")["ok"]
    adapter = root / "executor.ts"
    adapter.write_text("#!"+str(node)+"\n"+fixture.read_text())
    adapter.chmod(0o700)
    common=["sync","--executor",adapter,"--executor-account","example-fixture","--executor-namespace","tools.example_mail"]
    def sync(phase, fail=False):
        (home/"phase").write_text(phase)
        return run(*common,*(["--since","100","--until","200"] if phase=="empty" else ["--until","300"]),fail=fail)
    assert sync("empty")["through"]==200
    old=state()
    assert old[0]==(0,0) and old[1]["through"]==200
    print("PASS empty discovery committed a 200 checkpoint")
    for phase in ("bad-json","partial","crash","wrong-id"):
        code=sync(phase,True)
        assert state()==old,phase
        lines=[line for line in (home/"calls").read_text().splitlines() if line.startswith(phase+"|")]
        assert lines[-1]==phase+"|get_message|a2|FULL_CONTENT", lines
        print("PASS",phase,"on second message, exit",code,"and intact archive at checkpoint 200")
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("""CREATE TRIGGER stop_second BEFORE INSERT ON messages WHEN NEW.gmail_message_id='a2'
                        BEGIN SELECT RAISE(ABORT, 'synthetic second row'); END""")
        conn.commit()
    code=sync("mixed",True)
    assert state()==old
    with closing(sqlite3.connect(db)) as conn:
        for table in ("mailcrawl_mcr2", "items", "parts", "chunks", "origins"):
            if conn.execute("SELECT 1 FROM sqlite_schema WHERE name=?", (table,)).fetchone():
                assert conn.execute("SELECT count(*) FROM " + table).fetchone() == (0,), table
    print("PASS SQLite rolled back the first insert and MCR2 data after the second failed, exit",code)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP TRIGGER stop_second")
        conn.commit()
    result=sync("mixed")
    after=state()
    assert after[0]==(2,1) and after[1]["through"]==300 and result["n_new"]==2, (after,result)
    print("PASS retry imported two messages in one thread, advanced through 300")
    def mcr(action, *args):
        proc = subprocess.run([exe, "mcr2", action, db, *map(str, args)], env=env,
                              cwd=root, capture_output=True, timeout=20)
        assert proc.returncode == 0, (action, proc.stdout, proc.stderr)
        return json.loads(proc.stdout)
    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute("SELECT gmail_message_id, raw_sha256 FROM messages ORDER BY gmail_message_id").fetchall()
        counts = tuple(conn.execute("SELECT count(*) FROM " + t).fetchone()[0]
                       for t in ("items", "parts", "chunks", "origins"))
    ids = dict(rows)
    normal = run("search", "pear")
    hits = mcr("search", "pear")["hits"]
    assert len(hits) == 1 and hits[0]["item"] == ids["a1"], (normal, hits)
    assert [h["gmail_message_id"] for h in normal["hits"]] == ["a1"]
    card = mcr("open", "pear")
    assert card == mcr("show", ids["a1"]) and card["stored"] and "pear" in card["body"].lower()
    assert [h["gmail_message_id"] for h in run("search", "saffron")["hits"]] == ["a2"]
    assert [h["item"] for h in mcr("search", "saffron")["hits"]] == [ids["a2"]]
    fallback = mcr("open", "saffron")
    assert fallback == mcr("show", ids["a2"]) and "saffron" in fallback["body"].lower()
    part, = card["attachments"]
    dest = root / "recovered"
    mcr("read", ids["a1"], part["seq"], part["key"], dest)
    assert dest.read_bytes() == b"abcd"
    dest.unlink()
    for start, length in ((0, 1), (1, 2), (3, 1)):
        mcr("read", ids["a1"], part["seq"], part["key"], start, length, dest)
        assert dest.read_bytes() == b"abcd"[start:start + length]
        dest.unlink()
    mime = "\r\n".join([
        "From: Sender <sender@example.com>", "To: owner@example.com", "Subject: Orchard",
        "Message-ID: <pear@example.com>", 'Content-Type: multipart/mixed; boundary=X', "",
        "--X", "Content-Type: text/plain", "", "Williams pear", "--X",
        "Content-Type: application/octet-stream", 'Content-Disposition: attachment; filename="example.bin"',
        "Content-Transfer-Encoding: base64", "", "YWJjZA==", "--X--", ""
    ]).encode()
    mcr("restore", ids["a1"], dest)
    assert dest.read_bytes() == mime and hashlib.sha256(mime).hexdigest() == ids["a1"]
    dest.unlink()
    print("PASS account MCR2 search, open, show, restore and attachment ranges")
    before_calls=(home/"calls").read_text().count("get_message")
    result=sync("mixed")
    assert result["n_new"]==0 and result["n_existing"]==2 and state()==after,result
    assert (home/"calls").read_text().count("get_message")==before_calls
    assert all(x.split("|")[1] in ("search_threads","get_thread","list_labels","get_message") for x in (home/"calls").read_text().splitlines())
    with closing(sqlite3.connect(db)) as conn:
        assert counts == tuple(conn.execute("SELECT count(*) FROM " + t).fetchone()[0]
                               for t in ("items", "parts", "chunks", "origins"))
    print("PASS exact replay made zero message fetches and duplicated no MCR2 data")
    assert hashlib.sha256(exe.read_bytes()).hexdigest()==identity
    print("Unchanged native executable", identity)
    import plistlib
    bindir = root / "bin"
    bindir.mkdir()
    shutil.copy2(exe, bindir / "mailcrawl")
    runner = bindir / "executor"
    runner.write_text(f'#!/bin/sh\nexec "{node}" "{adapter}" "$@"\n')
    runner.chmod(0o700)
    renderer = fixture.with_name("render-agent.py")
    xml = subprocess.check_output([sys.executable, renderer, root, "personal", "example-fixture", "tools.example_mail"])
    job = plistlib.loads(xml)
    assert job["StartInterval"] == 900 and "--since" not in job["ProgramArguments"]
    assert "KeepAlive" not in job and "RunAtLoad" not in job
    (home / "phase").write_text("empty")
    scheduled = subprocess.run(job["ProgramArguments"], env=job["EnvironmentVariables"],
                               cwd=job["WorkingDirectory"], capture_output=True, text=True, timeout=20)
    assert scheduled.returncode == 0, (scheduled.stdout, scheduled.stderr)
    assert json.loads(scheduled.stdout)["n_new"] == 0
    assert state()[0] == (2, 1) and state()[1]["through"] > 300
    assert (home / "calls").read_text().count("get_message") == before_calls
    print("Rendered launchd command reused the checkpoint without reading messages. Job not loaded.")
    assert run("forget", "--yes")["messages"] == 2
    assert state() == ((0, 0), None)
    with closing(sqlite3.connect(db)) as conn:
        for table in ("items", "parts", "chunks", "origins"):
            assert conn.execute("SELECT count(*) FROM " + table).fetchone() == (0,), table
    assert mcr("search", "pear")["hits"] == []
    print("PASS forget cleared fetched messages, cursor and MCR2 data")

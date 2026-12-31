"""Exercise the real CLI with disposable synthetic archives and an offline checkpoint."""
import fcntl
from email.message import EmailMessage
from email.parser import BytesParser
from email.policy import default
import json
import os
from pathlib import Path
import runpy
import sqlite3
import subprocess
import sys
import tempfile
import time

lab = runpy.run_path(str(Path(__file__).with_name("verify-index-batches.py")))
binary = Path(sys.argv[1]).resolve()
engine = ("--embedder", "mlx-vlm")
embed = ("embed", *engine)


def test(root):
    env, command, cli = lab["fixture"](binary, root, 17, 12345)
    env.update({k: os.environ[k] for k in ("MAILCRAWL_VLM_MODEL", "MAILCRAWL_VLM_PYTHON",
                                         "MAILCRAWL_VLM_PACKAGES") if k in os.environ})
    scratch = root / "scratch"
    scratch.mkdir(mode=0o700)
    env["MAILCRAWL_VLM_SCRATCH"] = str(scratch)
    db, = (root / "archive").rglob("*.db")

    def read(sql):
        conn = sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def refuse(args, expected):
        p = subprocess.run(command(*args), cwd=root, env=env, capture_output=True, timeout=30)
        assert p.returncode and expected in p.stdout and b"orchid" not in p.stdout.lower(), p.stdout[:300]

    lease = os.open("/private/tmp/com.theangrypit.mailcrawl.mlx.lock", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(lease, fcntl.LOCK_EX | fcntl.LOCK_NB)
        refuse(embed, b"already in use")
        assert not read("SELECT name FROM sqlite_master WHERE name='blood_vector_identity'")
    finally:
        os.close(lease)
    assert lab["normal"]()
    start = time.monotonic()
    assert cli(*embed)["embedded"] == 17
    elapsed = time.monotonic()-start
    before = lab["vectors"](root, 17)
    assert read("SELECT fingerprint FROM blood_vector_identity")[0][0].startswith("mlx-vlm-")
    refuse(("embed", "--embedder", "fake"), b"mismatch")
    interpreter = env["MAILCRAWL_VLM_PYTHON"]
    trap = root/"unexpected"
    script = root/"trap"
    script.write_text(f'#!/bin/sh\n/usr/bin/touch "{trap}"\nexit 19\n')
    script.chmod(0o700)
    env["MAILCRAWL_VLM_PYTHON"] = str(script)
    assert cli(*embed)["embedded"] == 0
    cli("search", "Orchid")
    assert not trap.exists()
    refuse((*embed, "--rebuild-vectors"), b"worker failed")
    assert trap.exists() and lab["vectors"](root, 17) == before
    env["MAILCRAWL_VLM_PYTHON"] = interpreter
    assert lab["normal"]()
    result = cli("search", "Orchid", "--semantic", *engine)
    assert "Orchid project" in json.dumps(result), list(result)
    print("text and rollback passed", elapsed, flush=True)
    synthetic = BytesParser(policy=default).parsebytes(Path(sys.argv[2]).read_bytes())
    png = next(part.get_payload(decode=True) for part in synthetic.walk()
               if part.get_content_type()=="image/png")
    msg = EmailMessage()
    msg["X-GM-THRID"] = "2011"
    msg["X-GM-MSGID"] = "999811"
    msg["Message-ID"] = "<picture@example.com>"
    msg["From"] = "owner@example.com"
    msg["To"] = "sender@example.com"
    msg["Subject"] = "Garden photo"
    msg["Date"] = "Thu, 02 Jan 2020 10:00:00 +0000"
    msg.set_content("Garden bulbs")
    msg.add_attachment(png, maintype="image", subtype="png", filename="garden.png")
    extra = root / "garden.mbox"
    extra.write_bytes(b"From owner@example.com Thu Jan 02 10:00:00 +0000 2020\n"+msg.as_bytes()+b"\n")
    assert cli("import","mbox",extra)["n_new"] == 1
    assert lab["normal"]()
    assert cli(*embed)["embedded"] == 1
    assert read("SELECT sum(image_count) FROM blood_vector_freshness") == [(1,)]
    assert cli(*embed)["embedded"] == 0
    assert not list(scratch.iterdir())
    print(json.dumps(dict(threads=17, seconds=elapsed, initial_rows=34, additional_threads=1, images=1, busy=True, rollback=True,
                          unchanged=0, semantic=True, no_implicit_launch=True)), flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        test(Path(d).resolve())

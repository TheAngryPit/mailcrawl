"""Prove incremental segment reuse for synthetic messages in the same thread."""
from email.message import EmailMessage
from pathlib import Path
import hashlib
import json
import os
import runpy
import sqlite3
import sys
import tempfile
import wave

run = runpy.run_path(str(Path(__file__).with_name("verify-vlm-media.py")))["run"]


def exercise(root, binary, data):
    archive = root / "archive"
    scratch = root / "scratch"
    scratch.mkdir(mode=0o700)
    config = root / "settings.toml"
    env = {k: v for k, v in os.environ.items() if k.startswith("MAILCRAWL_VLM_")}
    env.update(HOME=str(root), TMPDIR=str(root), MAILCRAWL_VLM_SCRATCH=str(scratch),
               PATH="/usr/bin:/bin", HF_HUB_OFFLINE="1")

    def cli(*args):
        return run([binary, "--json", "--config", config, "--home", archive,
                    *args, "--account", "personal"], root, env)

    def add(index, path):
        msg = EmailMessage()
        msg["Message-ID"] = f"<item{index}@example.com>"
        if index:
            msg["References"] = "<item0@example.com>"
        msg["Subject"] = "Synthetic fixture"
        msg["Date"] = f"Thu, 02 Jan 2020 10:00:0{index} +0000"
        msg["From"] = "sender@example.com"
        msg["To"] = "owner@example.com"
        msg.set_content("Attached.")
        msg.add_attachment(path.read_bytes(), maintype="audio", subtype="wav", filename="sample.wav")
        mbox = root / f"part{index}.mbox"
        with mbox.open("wb") as f:
            f.write(b"From sender@example.com Thu Jan 02 10:00:00 +0000 2020\n")
            f.write(msg.as_bytes())
            f.write(b"\n")
        result, stats = cli("import","mbox",mbox,"--export-attachments")
        assert result["n_new"] == 1, result
        return stats

    def segments():
        db, = archive.rglob("*.db")
        con = sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)
        try:
            assert con.execute("SELECT count(*) FROM threads").fetchone()[0] == 1
            return con.execute("SELECT ordinal,embedding FROM blood_media_segments ORDER BY digest,ordinal").fetchall()
        finally:
            con.close()

    cli("init","--email","owner@example.com")
    config.write_text(config.read_text()+"\n[inference]\nembeddings=true\nsearch-embedding=true\n")
    path = root/"large.wav"
    with wave.open(str(path),"wb") as w:
        w.setparams((1,2,32000,0,"NONE","not compressed"))
        for _ in range(333):
            w.writeframes(bytes(64000))
    assert path.stat().st_size > 16 * 1024**2
    ingestion = add(0,path)
    flags = ("embed","--embedder","mlx-vlm")
    first, stats = cli(*flags)
    assert first["embedded"] == 1
    original = segments()
    assert len(original)==34 and original[-1][0]==33
    add(1,data/"voice1.wav")
    old = archive/"attachments"/hashlib.sha256(path.read_bytes()).hexdigest()
    held = root/"held"
    old.rename(held)
    try:
        reply, updated = cli(*flags)
        assert reply["embedded"]==1
        merged = segments()
        assert len(merged)==35 and all(row in merged for row in original)
    finally:
        held.rename(old)
    assert cli(*flags)[0]["embedded"]==0
    assert not list(scratch.iterdir())
    return dict(bytes=path.stat().st_size, seconds=333, before=34, after=35, original_unavailable=True,
                unchanged=0, ingestion=ingestion, initial=stats, incremental=updated)


if __name__=="__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix="mailcrawl-p10.incremental.",dir="/private/tmp") as root:
        print(json.dumps(exercise(Path(root),Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())))

#!/usr/bin/env python3
"""Compare both Blood storage modes with the generated small.pst only."""
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(binary, lab, source):
    def run(*args, reject=False):
        result = subprocess.run([binary, *args], capture_output=True, timeout=60,
                                env={"HOME": str(lab), "PATH": "/usr/bin:/bin", "TMPDIR": str(lab)})
        assert result.returncode == (2 if reject else 0), result.stderr
        return result.stdout

    original = lab / "small.pst"
    shutil.copyfile(source, original)
    original.chmod(0o600)
    reports = []
    hits = []
    for mode in ("archive", "compact"):
        home = lab / mode
        cli = ("--json", "--home", home, "--config", lab / (mode + ".toml"))
        run(*cli, "init", "--account", "pstlab", "--email", "pstlab@example.com")
        reports.append(json.loads(run("pst", mode, home, original)))
        hits.append([h["archive_key"] for h in json.loads(
            run(*cli, "search", "lantern", "--account", "pstlab"))["hits"]])
        db = home / "pstlab.db"
        before = sha(db)
        assert json.loads(run("pst", mode, home, original)) == reports[-1]
        assert sha(db) == before
        other = "archive" if mode == "compact" else "compact"
        run("pst", other, home, original, reject=True)
        assert sha(db) == before
    assert reports[0] == reports[1] and hits[0] == hits[1] and hits[0]
    with closing(sqlite3.connect(lab / "archive/pstlab.db")) as old, closing(sqlite3.connect(db)) as new:
        assert new.execute("SELECT count(*) FROM pst_chunks").fetchone() == (0,)
        assert new.execute("SELECT count(*) FROM pst_records").fetchone() == (9,)
        assert new.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not new.execute("PRAGMA foreign_key_check").fetchall()
        for pk, raw in old.execute("SELECT msg_pk,raw_json FROM messages"):
            assert run("pst", "record", home, str(pk)).rstrip(b"\n") == raw.encode()
        target = lab / "part.bin"
        parts = new.execute("SELECT att_pk,size_bytes,file_sha256 FROM attachments ORDER BY att_pk").fetchall()
        assert len(parts) == 3 and sum(n == 0 for _, n, _ in parts) == 1
        for pk, size, digest in parts:
            cmd = ("pst", "attachment", home, original, str(pk), target)
            run(*cmd)
            assert target.stat().st_size == size and sha(target) == digest
            run(*cmd, reject=True)
            assert sha(target) == digest
            target.unlink()
        bad = lab / "bad.pst"
        bad.write_bytes(bytes(original.stat().st_size))
        bad.chmod(0o600)
        run("pst", "attachment", home, bad, "1", target, reject=True)
        assert not target.exists()
        new.execute("UPDATE attachments SET file_sha256=lower(hex(zeroblob(32))) WHERE att_pk=1")
        new.commit()
        run("pst", "attachment", home, original, "1", target, reject=True)
        assert not target.exists()
        new.execute("UPDATE attachments SET file_sha256=? WHERE att_pk=1", (parts[0][2],))
        new.execute("UPDATE pst_records SET content=zeroblob(length(content)) WHERE msg_pk=1")
        new.commit()
        run("pst", "record", home, "1", reject=True)
        run("pst", "compact", home, original, reject=True)
    print("Both layouts, exact records, search, attachments, replay and corruption checks passed")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3:
        raise SystemExit("Usage: verify-pst-compact.py BINARY GENERATED_SMALL_PST")
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="mailcrawl-p10.") as tmp:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(tmp), Path(sys.argv[2]))

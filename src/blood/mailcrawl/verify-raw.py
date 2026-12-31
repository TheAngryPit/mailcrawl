#!/usr/bin/env python3
"""Exercise MCR1 with a generated cedar fixture and synthetic incremental mail."""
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
    home = lab / "packed"
    home.mkdir(mode=0o700)
    cli = ("--json", "--home", home, "--config", lab / "config.toml")
    run(*cli, "init", "--account", "pstlab", "--email", "pstlab@example.com")
    report = json.loads(run("pst", "pack", home, original))
    db = home / "pstlab.db"
    saved = sha(db)
    assert json.loads(run("pst", "pack", home, original)) == report and sha(db) == saved
    digest = sha(original)
    expected = original.read_bytes()
    original.unlink()
    target = lab / "out"
    run("pst", "restore", home, digest, target)
    run("pst", "restore", home, digest, target, reject=True)
    assert target.read_bytes() == expected
    target.unlink()
    with closing(sqlite3.connect(db)) as conn:
        parts = conn.execute("select att_pk,file_sha256 from attachments").fetchall()
        assert len(parts) == 3
        for pk, h in parts:
            run("pst", "extract", home, str(pk), target)
            assert sha(target) == h
            target.unlink()
        blocks = home / "mcr1"
        seed = set(blocks.iterdir())
        for i in range(2):
            mail = lab / "sample.eml"
            mail.write_bytes((f"Message-ID: <{i}@example.com>\r\nDate: Thu, 01 Jan 2026 10:00:00 +0000\r\nFrom: a@example.com\r\nSubject: Zinnia {i}\r\n\r\n").encode() + b"abcdefghij\r\n" * 55000)
            mail.chmod(0o600)
            result = json.loads(run("pst", "add", home, mail))
            assert result == {"added": 1, "sha256": sha(mail)}
            before = sha(db)
            assert json.loads(run("pst", "add", home, mail))["added"] == 0
            assert sha(db) == before
            run("pst", "restore", home, sha(mail), target)
            assert target.read_bytes() == mail.read_bytes()
            target.unlink()
        assert conn.execute("select count(*) from messages where gmail_message_id like 'mcr1:%' and internal_date=1767261600").fetchone() == (2,)
        assert len(set(blocks.iterdir()) - seed) == 4
        assert len(json.loads(run(*cli, "search", "Zinnia", "--account", "pstlab"))["hits"]) == 2
        assert conn.execute("pragma integrity_check").fetchone() == ("ok",)
        queue = home / "incoming"
        queue.mkdir(mode=0o700)
        def deliver(index):
            item = queue / f"{index}.eml"
            item.write_bytes(f"Message-ID: <{index}@example.com>\r\nSubject: Orchid {index}\r\n\r\nTest".encode())
            item.chmod(0o600)
            return item
        one = deliver(1)
        deliver(3)
        run("pst", "sync", home, "3", reject=True)
        one.unlink()
        deliver(2)
        assert json.loads(run("pst", "sync", home, "3")) == {"previous": 1, "through": 3, "added": 2}
        assert json.loads(run("pst", "sync", home, "3"))["added"] == 0
        run("pst", "sync", home, "2", reject=True)
        run("pst", "sync", home, "504", reject=True)
        assert len(json.loads(run(*cli, "search", "Orchid", "--account", "pstlab"))["hits"]) == 3
        damaged = next(iter(seed))
        damaged.write_bytes(b"broken")
        run("pst", "restore", home, digest, target, reject=True)
        assert not target.exists()
        run("pst", "extract", home, str(parts[0][0]), target, reject=True)
        assert not target.exists()
    print("MCR1 passed restore, extraction, replay, deduplication, incremental search and corruption checks")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3:
        raise SystemExit("Usage: verify-raw.py BINARY GENERATED_SMALL_PST")
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="mailcrawl-p10.") as tmp:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(tmp), Path(sys.argv[2]))

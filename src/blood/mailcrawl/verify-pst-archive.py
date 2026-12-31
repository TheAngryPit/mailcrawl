#!/usr/bin/env python3
"""Exercise the native PST archive adapter on two generated exports."""
import base64
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_rows(db, expected):
    digest = expected["pst_sha256"]
    messages = {m["subject"]: m for m in expected["messages"]}
    assert len(messages) == expected["message_count"]
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
        assert con.execute("PRAGMA user_version").fetchone() == (18,)
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
        folders = {nid: json.loads(name) for nid, name in con.execute(
            "SELECT nid,name FROM pst_folders WHERE source=?", (digest,))}
        payloads = []
        for subject, body, raw, pk in con.execute(
                "SELECT subject,body_text_raw,raw_json,msg_pk FROM messages WHERE archive_key GLOB ?",
                (f"pst:pstlab/{digest}/*",)):
            wanted = messages.pop(subject)
            row = json.loads(raw)
            assert folders[row["folder"]] == wanted["folder"]
            assert row["subject"] == subject and body == row["body"] == wanted["body"]
            assert base64.b64decode(row["html_base64"], validate=True).decode() == wanted["html"]
            assert all(row[k] == wanted[k] for k in ("sender_name", "sender_email"))
            assert [(r["type"], r["email"]) for r in row["recipients"]] == [
                ({"to": 1, "cc": 2, "bcc": 3}[r["role"]], r["email"]) for r in wanted["recipients"]]
            assert con.execute(
                "SELECT filename,size_bytes,file_sha256 FROM attachments WHERE msg_pk=? ORDER BY att_pk",
                (pk,)).fetchall() == [(a["filename"], a["size"], a["sha256"]) for a in wanted["attachments"]]
            for part, want in zip(row["attachments"], wanted["attachments"], strict=True):
                assert part["long_name"] == want["filename"]
                assert part["sha256"] == want["sha256"] and part["size"] == want["size"]
                payloads.append((part["payload_offset"], want["size"], want["sha256"]))
        assert not messages and len(payloads) == expected["attachment_count"]
        for kind, ranges in (("original", [(0, expected["pst_size"], digest)]),
                             ("payloads", sorted(payloads))):
            chunks = iter(con.execute(
                "SELECT offset_bytes,content FROM pst_chunks WHERE source=? AND kind=? ORDER BY offset_bytes",
                (digest, kind)))
            pos = 0
            for offset, size, checksum in ranges:
                assert offset == pos
                h = hashlib.sha256()
                while pos < offset + size:
                    start, chunk = next(chunks)
                    assert start == pos and 0 < len(chunk) <= 262144
                    h.update(chunk)
                    pos += len(chunk)
                assert pos == offset + size and h.hexdigest() == checksum
            assert next(chunks, None) is None


def interrupt(command, db, env):
    wal = Path(str(db) + "-wal")
    assert not wal.exists() or wal.stat().st_size == 0
    with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            deadline = time.monotonic() + 180
            while proc.poll() is None and time.monotonic() < deadline:
                if wal.exists() and wal.stat().st_size >= 8 * 1024 * 1024:
                    proc.kill()
                    assert proc.wait(timeout=10) == -signal.SIGKILL
                    return
                time.sleep(0.01)
            raise AssertionError("No interruption during a write")
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=10)

def run(binary, fixtures, lab):
    dbdir = lab / "db"
    db = dbdir / "pstlab.db"
    env = {"HOME": str(lab), "PATH": "/usr/bin:/bin", "TMPDIR": str(lab)}
    cli = [binary, "--json", "--home", dbdir, "--config", lab / "settings.toml"]

    def invoke(command, reject=False):
        result = subprocess.run(command, env=env, capture_output=True, timeout=600)
        if reject:
            assert result.returncode == 2 and not result.stdout, result
            return
        assert result.returncode == 0, (command, result.stderr, result.stdout)
        return json.loads(result.stdout)

    invoke([*cli, "init", "--account", "pstlab", "--email", "pstlab@example.com"])
    archive = [binary, "pst", "archive", dbdir]
    mbox = lab / "seed.mbox"
    mbox.write_bytes(
        b"From author@example.com Thu Jan 02 10:00:00 +0000 2020\n"
        b"From: Author <author@example.com>\nTo: Owner <pstlab@example.com>\n"
        b"Subject: Evergreen control\nMessage-ID: <control@example.com>\n"
        b"Date: Thu, 02 Jan 2020 10:00:00 +0000\nContent-Type: text/plain\n\n"
        b"Existing synthetic archive.\n\n")
    mbox.chmod(0o600)
    invoke([*cli, "import", "mbox", mbox, "--account", "pstlab"])
    control = [*cli, "search", "evergreen", "--account", "pstlab"]
    prior = invoke(control)["hits"]
    assert len(prior) == 1
    total = 1
    for name in ("small", "mixed"):
        source = lab / f"{name}.pst"
        shutil.copyfile(fixtures / source.name, source)
        source.chmod(0o600)
        expected = json.loads((fixtures / f"{source.name}.expected.json").read_text())
        assert sha(source) == expected["pst_sha256"]
        command = [*archive, source]
        if name == "small":
            invoke([binary, "pst", "import", dbdir, source], reject=True)
            link = lab / "link.pst"
            link.symlink_to(source)
            invoke([*archive, link], reject=True)
            bad = lab / "bad.pst"
            bad.write_bytes(source.read_bytes()[:-512])
            bad.chmod(0o600)
            invoke([*archive, bad], reject=True)
        else:
            assert source.stat().st_size > 2**30 and expected["message_count"] > 4096
            interrupt(command, db, env)
            with closing(sqlite3.connect(db)) as con:
                assert con.execute("SELECT count(*) FROM messages").fetchone() == (total,)
                assert con.execute("SELECT count(*) FROM pst_sources").fetchone() == (1,)
                assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            verify_rows(db, small)
            print("Interrupted WAL write rolled back, earlier archive intact", flush=True)
        result = subprocess.run(["/usr/bin/time", "-lp", *command], capture_output=True,
                                env=env, timeout=600)
        assert result.returncode == 0, result.stderr
        report = json.loads(result.stdout)
        peak = int(re.search(rb"(\d+)\s+maximum resident", result.stderr)[1])
        elapsed = float(re.search(rb"real\s+([0-9.]+)", result.stderr)[1])
        print(name, report, elapsed, "seconds", round(peak / 2**20, 1), "MiB", flush=True)
        assert peak < 256 * 2**20
        assert report["sha256"] == expected["pst_sha256"]
        assert report["messages"] == expected["message_count"]
        assert report["attachments"] == expected["attachment_count"]
        assert report["payload_bytes"] == sum(
            a["size"] for m in expected["messages"] for a in m["attachments"])
        total += report["messages"]
        verify_rows(db, expected)
        assert [h["archive_key"] for h in invoke(control)["hits"]] == [prior[0]["archive_key"]]
        before = sha(db)
        assert invoke(command) == report and sha(db) == before
        with closing(sqlite3.connect(db)) as con:
            assert con.execute("SELECT count(*) FROM messages").fetchone() == (total,)
            assert con.execute("SELECT n_seen,n_new FROM import_runs WHERE source='pst' AND source_manifest_sha256=?",
                               (report["sha256"],)).fetchall() == [(report["messages"], report["messages"])]
            assert con.execute("SELECT value FROM cursors WHERE stream='pst'").fetchone() == (report["sha256"],)
            assert con.execute("SELECT count(*) FROM ledger WHERE action='import' AND ref=?",
                               (report["sha256"],)).fetchone() == (1,)
        for message in (expected["messages"][0], expected["messages"][-1]):
            marker = message["subject"].split()[-1]
            hits = invoke([*cli, "search", marker, "--account", "pstlab"])["hits"]
            assert any(report["sha256"] in h["archive_key"] for h in hits), marker
        if name == "small":
            small = expected
        print(name, "metadata, original, payloads, replay and search passed", flush=True)
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("UPDATE pst_chunks SET content=zeroblob(length(content)) "
                    "WHERE source=? AND kind='payloads' AND offset_bytes=0", (small["pst_sha256"],))
        assert con.total_changes == 1
    before = sha(db)
    invoke([*archive, lab / "small.pst"], reject=True)
    assert sha(db) == before
    assert not (dbdir / "pst.sqlite").exists()
    print("Corrupt stored attachment refused, database unchanged")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3:
        raise SystemExit("Usage: verify-pst-archive.py BINARY FIXTURE_DIRECTORY")
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="mailcrawl-p10.") as tmp:
        run(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True), Path(tmp))

#!/usr/bin/env python3
"""Exercise the private native importer with generated PSTs, without buffering their bytes."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile


def file_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(262144), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(binary, fixtures, lab):
    archive = lab / "archive"
    archive.mkdir(mode=0o700)
    db = archive / "pst.sqlite"

    def invoke(action, arg, reject=False):
        result = subprocess.run(
            ["/usr/bin/time", "-lp", binary, "pst", action, archive, arg],
            env={"HOME": str(lab), "PATH": "/usr/bin:/bin", "TMPDIR": str(lab)},
            timeout=420, capture_output=True, text=True,
        )
        assert list(archive.iterdir()) == [db]
        if reject:
            assert result.returncode == 2 and not result.stdout
            return
        assert result.returncode == 0, (arg, result.stderr)
        peak = int(re.search(r"(\d+) +maximum resident", result.stderr)[1])
        elapsed = float(re.search(r"real +([0-9.]+)", result.stderr)[1])
        if action == "import":
            print(f"{arg.name} {elapsed:.2f}s {peak / 1048576:.1f} MiB", flush=True)
        return json.loads(result.stdout), peak

    def copy(name):
        p = lab / name
        shutil.copyfile(fixtures / name, p)
        p.chmod(0o600)
        return p

    seed = copy("contacts.pst")
    invoke("import", seed)
    with sqlite3.connect(db) as con:
        con.execute("""CREATE TRIGGER stop_write BEFORE INSERT ON pst_chunks
                     WHEN new.kind='payloads' AND new.offset_bytes>=1048576
                     BEGIN SELECT raise(ABORT,'synthetic failure'); END""")
    con.close()
    before = file_hash(db)
    invoke("import", copy("stream-1x64.pst"), reject=True)
    assert file_hash(db) == before
    with sqlite3.connect(db) as con:
        con.execute("DROP TRIGGER stop_write")
    con.close()

    peak_rss = []
    count = 1
    for n, mib in [(1, 64), (32, 8), (64, 8), (1, 512)]:
        path = copy(f"stream-{n}x{mib}.pst")
        digest = file_hash(path)
        report, rss = invoke("import", path)
        assert report["sha256"] == digest and report["messages"] == n
        assert report["attachments"] == n
        again, replay_rss = invoke("import", path)
        assert report == again and file_hash(path) == digest
        peak_rss.extend([rss, replay_rss])
        count += n
        with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as con:
            assert con.execute("SELECT count(*) FROM records").fetchone() == (count,)
            assert con.execute("SELECT count(*) FROM terms").fetchone() == (count,)
            doc = json.loads(con.execute("SELECT projection FROM sources WHERE digest=?", (digest,)).fetchone()[0])
            rows = con.execute("SELECT offset_bytes,content FROM pst_chunks WHERE source=? AND kind='original' ORDER BY offset_bytes", (digest,))
            with path.open("rb") as original:
                for offset, chunk in rows:
                    assert 0 < len(chunk) <= 262144 and offset == original.tell()
                    assert chunk == original.read(len(chunk))
                assert original.read(1) == b""
            rows = iter(con.execute("SELECT offset_bytes,content FROM pst_chunks WHERE source=? AND kind='payloads' ORDER BY offset_bytes", (digest,)))
            pos = 0
            samples = bytes(range(256)) * 1024
            for i, message in enumerate(doc["messages"]):
                part, = message["attachments"]
                assert part["payload_offset"] == pos and part["payload_base64"] is None
                assert part["size"] == mib * 1048576 + 4
                sha = hashlib.sha256()
                for _ in range(mib * 4):
                    offset, data = next(rows)
                    assert offset == pos and data == samples
                    sha.update(data)
                    pos += len(data)
                offset, data = next(rows)
                assert offset == pos and data == i.to_bytes(4, "little")
                sha.update(data)
                pos += len(data)
                assert sha.hexdigest() == part["sha256"]
            assert next(rows, None) is None
        con.close()
        path.unlink()

    hits, _ = invoke("search", "lantern")
    assert len(hits) == 50
    with sqlite3.connect(db) as con:
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
        large = copy("stream-1x512.pst")
        changed = con.execute("""UPDATE pst_chunks SET content=zeroblob(length(content))
                              WHERE source=? AND kind='payloads' AND offset_bytes=?""",
                              (file_hash(large), 512 * 1048576 - 262144))
        assert changed.rowcount == 1
    con.close()
    before = file_hash(db)
    invoke("import", large, reject=True)
    assert file_hash(db) == before
    print(f"{count} records, rollback, replay, chunk bytes, search and corruption refusal passed")
    assert max(peak_rss) < 128 * 1048576, peak_rss


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3:
        raise SystemExit("Usage: python3 verify-pst-stream.py MAILCRAWL SYNTHETIC_FIXTURES")
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="mailcrawl-p10.") as tmp:
        run(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]), Path(tmp))

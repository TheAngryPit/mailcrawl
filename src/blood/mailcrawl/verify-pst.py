#!/usr/bin/env python3
"""Exercise an isolated, relocated native CLI with approved synthetic inputs."""
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile


def verify(binary, fixtures, lab):
    archive = lab / "archive"
    archive.mkdir(mode=0o700)
    db = archive / "pst.sqlite"

    def run(action, arg, *, reject=False):
        result = subprocess.run(
            [binary, "pst", action, archive, arg], capture_output=True, timeout=45,
            env={"HOME": str(lab), "PATH": "/usr/bin:/bin", "TMPDIR": str(lab)},
        )
        if reject:
            assert result.returncode == 2 and not result.stdout
            return
        assert result.returncode == 0, (arg, result.stderr)
        return json.loads(result.stdout)

    def copy(name):
        path = lab / (name + ".pst")
        shutil.copyfile(fixtures / path.name, path)
        path.chmod(0o600)
        return path

    run("search", "alpha", reject=True)
    run("import", copy("invalid"), reject=True)
    assert not list(archive.iterdir())
    count = parts = nested = links = 0
    names = ["alpha-synthetic", "batch", "folders", "bodies", "large", "references", "empty", "ole"]
    if (fixtures / "contacts.pst").exists():
        names.append("contacts")
    else:
        print("No contacts.pst supplied. Populated recipient verification outstanding.")
    for name in names:
        path = copy(name)
        original = path.read_bytes()
        report = run("import", path)
        assert report["sha256"] == hashlib.sha256(original).hexdigest()
        assert report == run("import", path)
        assert path.read_bytes() == original
        with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as con:
            assert con.execute("PRAGMA user_version").fetchone() == (2,)
            digest = report["sha256"]
            raw, = con.execute("SELECT projection FROM sources WHERE digest=?", (digest,)).fetchone()
            rows = con.execute("SELECT offset_bytes,content FROM pst_chunks WHERE source=? AND kind='original' ORDER BY offset_bytes", (digest,))
            pos = 0
            for offset, chunk in rows:
                assert offset == pos and 0 < len(chunk) <= 262144
                assert chunk == original[pos:pos+len(chunk)]
                pos += len(chunk)
            assert pos == len(original)
            messages = json.loads(raw)["messages"]
            assert len(messages) == report["messages"]
            if name == "contacts":
                message, = messages
                assert message["sender_email"] == "sender@example.com"
                assert message["headers"] == "From: sender@example.com\r\nTo: reader@example.com\r\n"
                assert [(r["type"], r["smtp"]) for r in message["recipients"]] == [
                    (1, "reader@example.com"), (2, "copy@example.com"), (3, "hidden@example.com")]
            if name == "large":
                part, = messages[0]["attachments"]
                assert part["size"] == 35651587
                assert part["sha256"] == "85417f0ed381441a614b1b118e72213338cbd6279e32c956ad431de4ec681523"
            count += len(messages)
            assert con.execute("SELECT count(*) FROM records").fetchone() == (count,)
            assert con.execute("SELECT count(*) FROM terms").fetchone() == (count,)
            for message in messages:
                nested += message["parent_path"] is not None
                for part in message["attachments"]:
                    if part["method"] in (2, 3, 4, 7):
                        assert name == "references"
                        assert part["reference_path"] == "https://example.com/never-fetch"
                        assert all(part[key] is None for key in ("size", "sha256", "payload_base64"))
                        links += 1
                    elif part["method"] in (1, 6):
                        assert part["payload_base64"] is None
                        start = part["payload_offset"]
                        rows = con.execute("SELECT content FROM pst_chunks WHERE source=? AND kind='payloads' AND offset_bytes>=? AND offset_bytes<? ORDER BY offset_bytes",
                                           (digest, start, start + part["size"]))
                        data = b"".join(row[0] for row in rows)
                        assert hashlib.sha256(data).hexdigest() == part["sha256"]
                        assert len(data) == part["size"]
                        if name == "empty":
                            assert part["method"] == 1 and data == b""
                        if name == "ole":
                            assert part["method"] == 6 and data == b"Synthetic opaque object bytes"
                        parts += 1
                    else:
                        assert part["method"] == 5
        con.close()
    assert nested == 3 and links == 4 and parts == 54 + ("contacts" in names)
    hits = run("search", "Delta")
    assert len(hits) == 1 and hits[0]["id"] == 2097284 and hits[0]["path"].count("/") == 4
    assert run("search", "cardboard") and run("search", "garden")
    assert run("search", "pear") and run("search", "submarine")
    assert not run("search", "absenttoken987")
    before = db.read_bytes()
    for negative in ("types", "bad-ole", "unknown"):
        run("import", copy(negative), reject=True)
    link = lab / "alias.pst"
    link.symlink_to(path)
    run("import", link, reject=True)
    path.write_bytes(original[:-1])
    run("import", path, reject=True)
    assert db.read_bytes() == before
    assert list(archive.iterdir()) == [db] and db.stat().st_mode & 0o077 == 0
    archive = lab / "legacy"
    archive.mkdir(mode=0o700)
    db = archive / "pst.sqlite"
    db.touch(mode=0o600)
    with sqlite3.connect(db) as con:
        con.executescript("""
            PRAGMA application_id=1347638321;
            PRAGMA user_version=1;
            CREATE TABLE sources(original BLOB NOT NULL, digest TEXT PRIMARY KEY,
                                 projection TEXT NOT NULL CHECK(json_valid(projection)));
            CREATE TABLE records(pk INTEGER PRIMARY KEY, source TEXT NOT NULL REFERENCES sources,
                ordinal INTEGER NOT NULL, folder INTEGER NOT NULL, native_id INTEGER NOT NULL,
                path TEXT NOT NULL, parent_path TEXT, UNIQUE(source,ordinal), UNIQUE(source,path),
                FOREIGN KEY(source,parent_path) REFERENCES records(source,path));
            CREATE VIRTUAL TABLE terms USING fts5(subject,body,sender);
        """)
    con.close()
    legacy = copy("alpha-synthetic")
    report = run("import", legacy)
    before = db.read_bytes()
    assert run("import", legacy) == report and db.read_bytes() == before
    assert run("search", "Delta")
    with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as con:
        assert con.execute("PRAGMA user_version").fetchone() == (1,)
        assert con.execute("SELECT original FROM sources").fetchall() == [(legacy.read_bytes(),)]
    con.close()
    print("Legacy v1 import, replay and search passed without migration.")
    print(f"{len(names)} byte-identical sources, {count} records, {nested} embedded, {parts} payloads, {links} inert references. Replay, search and refusals passed.")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 3:
        raise SystemExit("Usage: python3 verify-pst.py MAILCRAWL SYNTHETIC_FIXTURES")
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="mailcrawl-p10.") as tmp:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]), Path(tmp))

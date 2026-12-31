#!/usr/bin/env python3
"""Exercise the private MCR2 CLI with generated messages and binary data."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile


def verify(binary, root):
    db = root / "db"
    mime = db / "mime"
    files = db / "attachment"
    mime.mkdir(parents=True)
    files.mkdir()
    env = {"HOME": str(root), "TMPDIR": str(root), "PATH": "/usr/bin:/bin"}

    def run(action, *args, refused=False):
        result = subprocess.run([binary, "mcr2", action, db, *map(str, args)],
                                env=env, cwd=root, capture_output=True, timeout=60)
        assert result.returncode == (2 if refused else 0), result.stderr[:200]
        return result.stdout

    payload = bytes(range(256)) * 1100
    body = base64.encodebytes(payload)
    messages = []
    for i, eol in enumerate((b"\r\n", b"\n")):
        message = b"Subject: example " + str(i).encode() + b"\nContent-Type: multipart/mixed; boundary=X\n\n--X\nContent-Disposition: attachment\nContent-Transfer-Encoding: base64\n\n" + body + b"\n--X--\n"
        messages.append(message.replace(b"\n", eol))
    for i, data in enumerate(messages + [messages[0]]):
        (mime / str(i)).write_bytes(data)
    (files / "0").write_bytes(payload)
    (files / "1").write_bytes(b"")
    run("eml", 2)
    run("eml", 1, 2)
    run("eml", 3)
    run("attachments", 2)
    with sqlite3.connect(db / "mcr2.sqlite") as conn:
        assert conn.execute("SELECT count(*) FROM origins").fetchone() == (5,)
        assert conn.execute("SELECT count(*) FROM items").fetchone() == (4,)
        assert conn.execute("SELECT count(*),count(DISTINCT blocks) FROM parts WHERE kind='attachment'").fetchone() == (3, 1)
        dest = root / "recovered"
        item = hashlib.sha256(messages[0]).hexdigest()
        part, = json.loads(run("list", item))
        assert part["blocks"] == 2
        conn.executescript("DROP TABLE docs_fts; DROP TABLE pst_files; DROP TABLE docs;")
        run("search", "example", refused=True)
        for _ in range(2):
            assert json.loads(run("index")) == {"messages": 2, "unavailable": 0}
        conn.execute("VACUUM")
        card = json.loads(run("show", item))
        assert card["attachments"] == [part] and card["untrusted"] is True
        assert json.loads(run("open", "example 0")) == card
        many = json.loads(run("search", "example"))
        assert len(many["hits"]) == 2 and json.loads(run("open", "example")) == many
        assert not any("body" in hit for hit in many["hits"])
        digest = hashlib.sha256(payload).hexdigest()
        conn.execute("INSERT INTO pst_files VALUES(?,0,?)", (item, digest))
        conn.commit()
        run("file", item, 0, "0" * 64, dest, refused=True)
        assert not dest.exists()
        assert json.loads(run("file", item, 0, digest, dest)) == {"size": len(payload), "sha256": digest}
        assert dest.read_bytes() == payload
        dest.unlink()
        conn.execute("DELETE FROM pst_files")
        conn.commit()
        args = (item, part["seq"], part["key"])
        run("read", *args, dest)
        assert dest.read_bytes() == payload
        dest.unlink()
        for start, count in [(0, 1), (262143, 2), (262144, 1), (len(payload) - 1, 1)]:
            run("read", *args, start, count, dest)
            assert dest.read_bytes() == payload[start:start + count]
            dest.unlink()
        for start, count in [(0, 0), (len(payload), 1), (len(payload)-1, 2), (1, 2**64-1)]:
            run("read", *args, start, count, dest, refused=True)
            assert not dest.exists()
        run("read", hashlib.sha256(messages[1]).hexdigest(), *args[1:], dest, refused=True)
        assert not dest.exists()
        dest.write_bytes(b"keep")
        run("read", *args, dest, refused=True)
        assert dest.read_bytes() == b"keep"
        dest.unlink()
        for data in messages + [payload, b""]:
            digest = hashlib.sha256(data).hexdigest()
            run("restore", digest, dest)
            assert dest.read_bytes() == data
            dest.unlink()
        (mime / "0").write_bytes(b"changed")
        run("eml", 1, refused=True)
        assert conn.execute("SELECT count(*) FROM items").fetchone() == (4,)
        key = (item, part["seq"])
        refs, = conn.execute("SELECT blocks FROM parts WHERE item=? AND seq=?", key).fetchone()
        update = "UPDATE parts SET blocks=? WHERE item=? AND seq=?"
        conn.execute(update, (refs[64:] + refs[:64], *key))
        conn.commit()
        run("read", *args, 0, 1, dest, refused=True)
        assert not dest.exists()
        conn.execute(update, (refs, *key))
        conn.execute("UPDATE chunks SET frame=zeroblob(6) WHERE id=?", (hashlib.sha256(payload[262144:]).hexdigest(),))
        conn.commit()
        run("read", *args, 0, 1, dest)
        assert dest.read_bytes() == payload[:1]
        dest.unlink()
        run("read", *args, 262143, 2, dest, refused=True)
        run("read", *args, dest, refused=True)
        assert not dest.exists()
        # Simulate a pre-index PST record using a single literal block.
        raw = json.dumps({"subject": "Tree", "body": "Cedar grove"}).encode()
        record = hashlib.sha256(raw).hexdigest()
        large = json.dumps({"subject": "Hill", "body": "Hawthorn", "padding": "x" * 524288}).encode()
        cached = hashlib.sha256(large).hexdigest()
        (files / "2").write_bytes(raw)
        (files / "3").write_bytes(large)
        run("attachments", 2, 2)
        for i, key in enumerate((record, cached), start=1):
            conn.execute("UPDATE origins SET source=? WHERE item=?", (f"pst:{i}", key))
            conn.execute("UPDATE parts SET kind='record' WHERE item=?", (key,))
        conn.commit()
        assert json.loads(run("index")) == {"messages": 4, "unavailable": 0}
        assert conn.execute("SELECT body FROM docs WHERE item=?", (record,)).fetchone() == (None,)
        assert json.loads(run("open", "grove"))["body"] == "Cedar grove"
        conn.execute("UPDATE chunks SET frame=zeroblob(6)")
        conn.commit()
        assert json.loads(run("search", "grove"))["hits"][0]["item"] == record
        run("show", record, refused=True)
        assert json.loads(run("show", cached))["body"] == "Hawthorn"
        assert json.loads(run("open", "example 0")) == card
        conn.execute("UPDATE docs SET body='changed' WHERE item=?", (item,))
        conn.commit()
        run("show", item, refused=True)
        run("restore", hashlib.sha256(payload).hexdigest(), dest, refused=True)
        assert not dest.exists()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="mailcrawl-p10.") as lab:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(lab))
    print("PASS MCR2 content reuse, incremental import, replay, restore, direct ranges, stale selection and corruption")

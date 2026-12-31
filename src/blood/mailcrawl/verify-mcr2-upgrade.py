#!/usr/bin/env python3
"""Exercise automatic MCR2 catalog migration with synthetic MIME and PST records."""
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
                                cwd=root, env=env, capture_output=True, timeout=60)
        assert result.returncode == (2 if refused else 0), (action, result.returncode, result.stderr[:500])
        return result.stdout

    message = b"Subject: Orchard\r\nFrom: a@example.com\r\nContent-Type: text/plain\r\n\r\nApricot harvest\r\n"
    record = json.dumps({"subject": "Tree", "body": "Cedar grove"}).encode()
    mime_id = hashlib.sha256(message).hexdigest()
    pst_id = hashlib.sha256(record).hexdigest()
    (mime / "0").write_bytes(message)
    (files / "0").write_bytes(record)
    run("eml", 1)
    run("attachments", 1)
    path = db / "mcr2.sqlite"
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE origins SET source='pst:1' WHERE item=?", (pst_id,))
        conn.execute("UPDATE parts SET kind='record' WHERE item=?", (pst_id,))
        conn.commit()
    assert json.loads(run("index")) == {"messages": 2, "unavailable": 0}
    pst_card = json.loads(run("show", pst_id))
    mime_card = json.loads(run("show", mime_id))
    assert pst_card["body"] == "Cedar grove" and "Apricot harvest" in mime_card["body"]

    # Recreate the 50e883a catalog, retaining its data and external-content FTS.
    with sqlite3.connect(path) as conn:
        rows = conn.execute("SELECT rowid,item,subject,sender,body,checksum FROM docs ORDER BY rowid").fetchall()
        rows = [(*row[:4], pst_card["body"] if row[1] == pst_id else row[4], row[5]) for row in rows]
        conn.executescript("""
            DROP TABLE docs_fts;
            DROP TABLE docs;
            CREATE TABLE docs(rowid INTEGER PRIMARY KEY,item TEXT UNIQUE NOT NULL REFERENCES items(id),subject TEXT NOT NULL,sender TEXT NOT NULL,body TEXT NOT NULL,checksum TEXT NOT NULL);
            CREATE VIRTUAL TABLE docs_fts USING fts5(subject,sender,body,content='docs');
            CREATE INDEX unavailable ON docs(checksum) WHERE checksum='';
        """)
        conn.executemany("INSERT INTO docs VALUES(?,?,?,?,?,?)", rows)
        conn.execute("INSERT INTO docs_fts(docs_fts) VALUES('rebuild')")
        conn.commit()

    def snapshot():
        with sqlite3.connect(path) as conn:
            return tuple(conn.iterdump())

    before = snapshot()
    assert json.loads(run("show", pst_id)) == pst_card
    assert json.loads(run("show", mime_id)) == mime_card
    assert {hit["item"] for hit in json.loads(run("search", "grove"))["hits"]} == {pst_id}
    assert snapshot() == before, "legacy reads changed the database"

    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE docs SET checksum=? WHERE item=?", ("0" * 64, pst_id))
        conn.commit()
    corrupt = snapshot()
    run("index", refused=True)
    assert snapshot() == corrupt, "failed migration did not roll back"
    with sqlite3.connect(path) as conn:
        original = next(row[5] for row in rows if row[1] == pst_id)
        conn.execute("UPDATE docs SET checksum=? WHERE item=?", (original, pst_id))
        conn.commit()

    with sqlite3.connect(path) as conn:
        key, frame = conn.execute("SELECT id,frame FROM chunks WHERE id=?", (pst_id,)).fetchone()
        conn.execute("UPDATE chunks SET frame=zeroblob(6) WHERE id=?", (key,))
    broken = snapshot()
    run("index", refused=True)
    assert snapshot() == broken
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE chunks SET frame=? WHERE id=?", (frame, key))
    assert snapshot() == before

    # A conflict after the new FTS table is populated rolls back the DDL too.
    (mime / "0").write_bytes(b"Subject: changed\r\n\r\nnew")
    run("eml", 1, refused=True)
    assert snapshot() == before
    (mime / "0").write_bytes(message)
    assert json.loads(run("eml", 1)) == 1
    assert json.loads(run("index")) == {"messages": 2, "unavailable": 0}
    with sqlite3.connect(path) as conn:
        info = {row[1]: row for row in conn.execute("PRAGMA table_info(docs)")}
        assert info["body"][3] == 0
        assert conn.execute("SELECT body FROM docs WHERE item=?", (pst_id,)).fetchone() == (None,)
        fts, = conn.execute("SELECT sql FROM sqlite_master WHERE name='docs_fts'").fetchone()
        assert "content=''" in fts.lower().replace(' ', '')
    with sqlite3.connect(path) as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_schema WHERE name='mcr2_reclaim'").fetchall()
        conn.execute("CREATE TABLE mcr2_reclaim(pending INTEGER PRIMARY KEY)")
    assert json.loads(run("index")) == {"messages": 2, "unavailable": 0}
    with sqlite3.connect(path) as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_schema WHERE name='mcr2_reclaim'").fetchall()
    migrated = snapshot()
    assert json.loads(run("index")) == {"messages": 2, "unavailable": 0}
    assert snapshot() == migrated, "retry changed the migrated database"
    assert json.loads(run("show", pst_id)) == pst_card
    assert json.loads(run("show", mime_id)) == mime_card
    for term, item in (("grove", pst_id), ("harvest", mime_id)):
        assert {hit["item"] for hit in json.loads(run("search", term))["hits"]} == {item}
        assert json.loads(run("open", term))["item"] == item
    assert snapshot() == migrated, "reads changed the migrated database"


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    if len(sys.argv) != 2:
        raise SystemExit("usage: verify-mcr2-upgrade.py BINARY")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="mailcrawl-p10.") as lab:
        verify(Path(sys.argv[1]).resolve(strict=True), Path(lab))
    print("PASS MCR2 legacy upgrade, rollback, retry and read-only access")

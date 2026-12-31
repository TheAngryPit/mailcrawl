#!/usr/bin/env python3
"""Verify the synthetic v3 PST importer in a disposable, owner-only lab."""

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile


def digest_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(262144), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_batches(con, digest, count, rows):
    batches = con.execute(
        "SELECT ordinal,projection FROM pst_batches WHERE source=? ORDER BY ordinal",
        (digest,),
    )
    position = 0
    for start, projection in batches:
        batch = json.loads(projection)
        assert start == position and isinstance(batch, list) and 0 < len(batch) <= 1024
        for stored in batch:
            folder = 32834 + 32 * (position // 100 + position // 10000)
            native = 131076 + 32 * (position + 1)
            locator = f"{folder}/{position % 100}"
            subject = f"Synthetic message {position + 1:07d}"
            body = "Synthetic example.com"
            if count == 100 and position == 0:
                subject, body = 'Reunião 📬 "Lisboa"', "Amanhã em 東京 example.com"
            assert stored == [folder, native, locator, subject, body], position
            assert next(rows, None) == (position, native, folder, locator, subject, body), position
            position += 1
    assert position == count and next(rows, None) is None


def run(binary, fixtures, lab, small):
    environment = {"HOME": str(lab), "PATH": "/usr/bin:/bin", "TMPDIR": str(lab)}

    def invoke(archive, action, argument, reject=False):
        result = subprocess.run(
            [
                "/usr/bin/time",
                "-lp",
                str(binary),
                "pst",
                action,
                str(archive),
                str(argument),
            ],
            env=environment,
            capture_output=True,
            text=True,
            timeout=7200,
        )
        if reject:
            assert result.returncode == 2 and not result.stdout, (
                result.returncode,
                result.stdout,
                result.stderr,
            )
            return None
        assert result.returncode == 0, (result.returncode, result.stderr)
        if action == "import":
            elapsed = float(re.search(r"real\s+([0-9.]+)", result.stderr)[1])
            peak = int(re.search(r"(\d+)\s+maximum resident", result.stderr)[1])
            print(
                f"{Path(argument).name}: {elapsed:.2f}s, peak RSS {peak / 1048576:.1f} MiB",
                flush=True,
            )
        return json.loads(result.stdout)

    def fixture(count):
        path = lab / f"{count}.pst"
        shutil.copyfile(fixtures / path.name, path)
        path.chmod(0o600)
        return path

    def check(archive, path, count):
        db = archive / "pst.sqlite"
        digest = digest_file(path)
        report = invoke(archive, "import", path)
        folders = 1 + (count + 99) // 100 + (count + 9999) // 10000
        assert report == {
            "sha256": digest,
            "messages": count,
            "folders": folders,
            "attachments": 0,
            "coverage": "unicode_subject_body",
        }, report
        before_replay = digest_file(db) if count <= 50000 else None
        again = invoke(archive, "import", path)
        assert again == report and digest_file(path) == digest
        if before_replay is not None:
            assert digest_file(db) == before_replay
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con, con:
            assert con.execute("PRAGMA user_version").fetchone() == (3,)
            assert (
                json.loads(
                    con.execute(
                        "SELECT projection FROM sources WHERE digest=?", (digest,)
                    ).fetchone()[0]
                )
                == report
            )
            chunks = con.execute(
                "SELECT offset_bytes,content FROM pst_chunks WHERE source=? AND kind='original' ORDER BY offset_bytes",
                (digest,),
            )
            with path.open("rb") as original:
                for offset, chunk in chunks:
                    assert offset == original.tell() and 0 < len(chunk) <= 262144
                    assert original.read(len(chunk)) == chunk
                assert not original.read(1)
            assert con.execute(
                "SELECT count(*) FROM records WHERE source=?", (digest,)
            ).fetchone() == (count,)
            rows = con.execute(
                "SELECT r.ordinal,r.native_id,r.folder,r.path,t.subject,t.body FROM records r JOIN terms t ON t.rowid=r.pk WHERE r.source=? ORDER BY r.ordinal",
                (digest,),
            )
            verify_batches(con, digest, count, rows)
        for number in (2 if count == 100 else 1, (count + 1) // 2, count):
            subject = f"Synthetic message {number:07d}"
            hits = invoke(archive, "search", subject)
            assert any(
                row["source"] == digest and row["subject"] == subject for row in hits
            ), (subject, hits)
        assert invoke(archive, "search", "example.com")
        assert invoke(archive, "search", "neverpresentxyz") == []
        return digest

    unicode_archive = lab / "unicode"
    unicode_archive.mkdir(mode=0o700)
    sample = fixture(100)
    check(unicode_archive, sample, 100)
    for query in ("Reunião", "東京"):
        hits = invoke(unicode_archive, "search", query)
        assert len(hits) == 1 and hits[0]["subject"] == 'Reunião 📬 "Lisboa"'

    archive = lab / "small"
    archive.mkdir(mode=0o700)
    first = fixture(10000)
    first_digest = check(archive, first, 10000)
    db = archive / "pst.sqlite"
    second = fixture(50000)
    with closing(sqlite3.connect(db)) as con, con:
        con.execute(
            "CREATE TRIGGER stop_batch BEFORE INSERT ON pst_batches WHEN new.ordinal > 0 BEGIN SELECT raise(ABORT,'synthetic failure'); END"
        )

    # SQLite may reuse free pages even when a transaction rolls back.
    def logical_state():
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as con:
            assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            return list(con.iterdump())

    before = logical_state()
    invoke(archive, "import", second, reject=True)
    assert logical_state() == before
    del before
    with closing(sqlite3.connect(db)) as con, con:
        con.execute("DROP TRIGGER stop_batch")
    second_digest = check(archive, second, 50000)
    assert first_digest != second_digest
    with closing(sqlite3.connect(db)) as con, con:
        assert con.execute("SELECT count(*) FROM sources").fetchone() == (2,)
        assert con.execute("SELECT count(*) FROM records").fetchone() == (60000,)
        assert con.execute("SELECT count(*) FROM terms").fetchone() == (60000,)
        assert (
            con.execute(
                "SELECT EXISTS(SELECT 1 FROM records a JOIN records b ON a.native_id=b.native_id WHERE a.source=? AND b.source=? AND a.ordinal=0 AND b.ordinal=0)",
                (first_digest, second_digest),
            ).fetchone()[0]
            > 0
        )
        assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert not con.execute("PRAGMA foreign_key_check").fetchall()
    with second.open("r+b") as stream:
        stream.seek(-1, 2)
        original = stream.read(1)
        stream.seek(-1, 2)
        stream.write(bytes([original[0] ^ 1]))
    before = digest_file(db)
    invoke(archive, "import", second, reject=True)
    assert digest_file(db) == before
    with second.open("r+b") as stream:
        stream.seek(-1, 2)
        stream.write(original)
    with closing(sqlite3.connect(db)) as con, con:
        con.execute(
            "UPDATE pst_batches SET projection=replace(projection,'Synthetic message','Tampered message') WHERE source=? AND ordinal=(SELECT max(ordinal) FROM pst_batches WHERE source=?)",
            (second_digest, second_digest),
        )
    before = digest_file(db)
    invoke(archive, "import", second, reject=True)
    assert digest_file(db) == before
    with closing(sqlite3.connect(db)) as con, con:
        con.execute(
            "UPDATE pst_batches SET projection=replace(projection,'Tampered message','Synthetic message') WHERE source=?",
            (second_digest,),
        )
        con.execute(
            "UPDATE terms SET body='tampered' WHERE rowid=(SELECT pk FROM records WHERE source=? AND ordinal=0)",
            (second_digest,),
        )
    before = digest_file(db)
    invoke(archive, "import", second, reject=True)
    assert digest_file(db) == before
    first.unlink()
    second.unlink()
    shutil.rmtree(archive)
    if not small:
        for count in (1000000, 2000000):
            archive = lab / f"archive-{count}"
            archive.mkdir(mode=0o700)
            path = fixture(count)
            check(archive, path, count)
            path.unlink()
            shutil.rmtree(archive)
    print(
        "Synthetic source, index, replay, search, rollback and corruption checks passed.",
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mailcrawl", type=Path)
    parser.add_argument("fixtures", type=Path)
    parser.add_argument("--small", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Do not disable assertions")
    with tempfile.TemporaryDirectory(
        dir="/private/tmp", prefix="mailcrawl-p10."
    ) as temp:
        run(
            args.mailcrawl.resolve(strict=True),
            args.fixtures.resolve(strict=True),
            Path(temp),
            args.small,
        )

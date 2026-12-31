#!/usr/bin/env python3
import base64
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile


NAMES = (
    "alpha-synthetic", "batch", "folders", "bodies", "large",
    "references", "empty", "ole", "threading",
)


def digest_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def check_corpus(fixtures, required):
    manifest = Path(__file__).with_name("pst-corpus-v1.sha256")
    entries = [line.split() for line in manifest.read_text().splitlines()]
    pins = {name: digest for digest, name in entries}
    assert len(entries) == len(pins) == len(required)
    assert set(pins) == {f"{name}.pst" for name in required}
    failures = []
    for name, digest in pins.items():
        path = fixtures / name
        if path.is_symlink() or not path.is_file():
            failures.append(f"{name} missing or not a regular file")
        elif digest_file(path) != digest:
            failures.append(f"{name} digest mismatch")
    if failures:
        raise SystemExit("PST corpus v1 incomplete: " + ", ".join(failures))


def lzfu_reference(expected):
    message, = json.loads(expected)["messages"]
    assert message["rtf_status"] == "decoded"
    packed = base64.b64decode(message["rtf_compressed_base64"], validate=True)
    assert packed[8:12] == b"LZFu"
    size = int.from_bytes(packed[4:8], "little")
    encoded = message["rtf_base64"].encode("ascii")
    raw = base64.b64decode(encoded, validate=True)
    if len(raw) == size:
        return expected
    # libpff 20261030 includes a trailing NUL outside the declared decompressed size.
    assert len(raw) == size + 1 and raw[-1] == 0
    field = b'"rtf_base64":"' + encoded + b'"'
    assert expected.count(field) == 1
    return expected.replace(field, b'"rtf_base64":"' + base64.b64encode(raw[:-1]) + b'"')


def projection_difference(actual, expected):
    if actual == expected:
        return None
    first = next((i for i, pair in enumerate(zip(actual, expected)) if pair[0] != pair[1]),
                 min(len(actual), len(expected)))
    return f"projection differs at byte {first} (native {len(actual)}, oracle {len(expected)})"


def oracle_read(oracle, source, scratch, stream):
    scratch.mkdir(mode=0o700)
    reader = oracle / "pst-projection"
    args = [
        "/usr/bin/sandbox-exec", "-D", f"PROGRAM={reader}",
        "-D", f"LIBRARY={oracle / 'libpff' / 'lib'}", "-D", f"INPUT={source}",
        "-D", f"SCRATCH={scratch}", "-f", str(oracle / "fixture.sb"), str(reader),
        "--stream" if stream else "--json", str(source),
    ]
    result = subprocess.run(args, cwd="/", env={"TMPDIR": str(scratch)},
                            capture_output=True, timeout=300)
    assert result.returncode == 0 and result.stdout, (source.name, result.stderr)
    return result.stdout


def compare_chunks(con, digest, kind, expected):
    chunks = con.execute(
        "SELECT offset_bytes, content FROM pst_chunks "
        "WHERE source=? AND kind=? ORDER BY offset_bytes", (digest, kind)
    )
    offset = 0
    with expected.open("rb") as stream:
        for position, content in chunks:
            assert position == offset and 0 < len(content) <= 262144, (kind, position, offset)
            assert stream.read(len(content)) == content, (kind, position)
            offset += len(content)
        assert not stream.read(1), (kind, offset)
    assert offset == expected.stat().st_size, (kind, offset, expected.stat().st_size)


def verify_tables(name, projection, payloads):
    message, = json.loads(projection)["messages"]
    large = name == "matrices"
    assert len(message["recipients"]) == (512 if large else 128)
    for slot, row in enumerate(message["recipients"]):
        email = f"user{slot:03}@example.com"
        assert row == {
            "type": slot % 3 + 1, "email": email,
            "name": None if large else f"Destinatário {slot:03}",
            "address_type": None if large else "SMTP",
            "smtp": None if large else email,
        }, (name, slot)
    assert len(message["attachments"]) == (224 if large else 128)
    with payloads.open("rb") as stream:
        for slot, part in enumerate(message["attachments"]):
            filename = f"synthetic-attachment-{slot:03}-original.bin"
            content = f"payload-{slot:03}".encode()
            assert part["slot"] == slot and part["id"] == 1029 + slot * 32
            assert part["short_name"] == part["long_name"] == filename
            assert part["method"] == 1 and part["size"] == len(content)
            assert stream.tell() == part["payload_offset"]
            assert stream.read(len(content)) == content
            assert part["sha256"] == hashlib.sha256(content).hexdigest()
        assert not stream.read(1)


def verify_attachment_count(name, projection, payloads=None):
    message, = json.loads(projection)["messages"]
    count = int(name.removeprefix("counts-"))
    assert message["subject"] == name and message["body"] == "synthetic marigold"
    assert len(message["attachments"]) == count
    offset = 0
    for slot, part in enumerate(message["attachments"]):
        filename = f"part-{slot:04}.bin"
        content = f"payload-{slot:04}".encode()
        assert part["id"] == 1029 + slot * 32 and part["slot"] == slot
        assert part["short_name"] == part["long_name"] == filename
        assert part["method"] == 1 and part["size"] == len(content)
        assert part["sha256"] == hashlib.sha256(content).hexdigest()
        if payloads is None:
            assert base64.b64decode(part["payload_base64"], validate=True) == content
            assert "payload_offset" not in part
        else:
            assert part["payload_base64"] is None and part["payload_offset"] == offset
            assert payloads.read(len(content)) == content
        offset += len(content)
    if payloads is not None:
        assert not payloads.read(1)


def verify_threading(projection):
    messages = json.loads(projection)["messages"]
    fields = {"rfc822_message_id", "in_reply_to", "references_hdr"}
    assert [(m["subject"], {k: m[k] for k in fields if k in m}) for m in messages] == [
        ("Root", {"rfc822_message_id": "<root@example.com>"}),
        ("Reply", {
            "rfc822_message_id": "<café@example.com>",
            "in_reply_to": "<root@example.com>",
            "references_hdr": "<root@example.com>",
        }),
        ("Follow-up", {
            "rfc822_message_id": "<followup@example.com>",
            "references_hdr": "<root@example.com> <café@example.com>",
        }),
        ("No threading fields", {}),
    ]


def compare_archive_messages(con, digest, messages, reference, payloads):
    # The archive streams in node order, while libpff walks folders.
    spans = []
    by_path = {m["path"]: m for m in reference["messages"]}
    for message in messages:
        expected = by_path.pop(message["path"])
        for part, original in zip(message["attachments"], expected["attachments"], strict=True):
            if "payload_offset" in original:
                spans.append((part.pop("payload_offset"), original.pop("payload_offset"), original["size"]))
        assert message == expected, message["path"]
    assert not by_path
    chunks = iter(con.execute("SELECT offset_bytes,content FROM pst_chunks "
                              "WHERE source=? AND kind='payloads' ORDER BY offset_bytes", (digest,)))
    pos = 0
    with payloads.open("rb") as stream:
        for start, at, size in sorted(spans, key=lambda span: (span[0], span[2])):
            assert start == pos
            stream.seek(at)
            while pos < start + size:
                offset, content = next(chunks)
                assert offset == pos and 0 < len(content) <= 262144
                assert content == stream.read(len(content))
                pos += len(content)
            assert pos == start + size
    assert next(chunks, None) is None and pos == payloads.stat().st_size


def verify(binary, oracle, fixtures, lab):
    assert not (binary.parent / "pst" / "pst-projection").exists(), "native executable has a libpff helper beside it"
    assert (oracle / "pst-projection").is_file() and (oracle / "fixture.sb").is_file()
    assert (oracle / "libpff" / "lib").is_dir()
    archive = lab / "archive"
    archive.mkdir(mode=0o700)

    def run(target, action, argument, reject=False):
        result = subprocess.run(
            [str(binary), "pst", action, str(target), str(argument)],
            capture_output=True, timeout=300,
            env={"HOME": str(lab), "PATH": "/usr/bin:/bin", "TMPDIR": str(lab)},
        )
        if reject:
            assert result.returncode == 2 and not result.stdout, (argument, result.returncode, result.stderr)
            return None
        assert result.returncode == 0, (argument, result.returncode, result.stderr)
        return json.loads(result.stdout)

    text_cases = {
        "string8-1252": ("Preço € café", "Ação amanhã €", "João €"),
        "string8-1250": ("Zażółć", "Później wrócę", "Łukasz"),
        "string8-1251": ("Привет", "Письмо завтра", "Иван"),
        "string8-1253": ("Καλημέρα", "Γράμμα αύριο", "Νίκος"),
        "string8-1254": ("Merhaba", "Yarın görüşürüz", "Çağla"),
        "string8-1255": ("שלום", "מכתב מחר", "דני"),
        "string8-1256": ("مرحبا", "رسالة غدا", "علي"),
        "string8-1257": ("Žodis", "Laiškas rytoj", "Ąžuolas"),
        "string8-1258": ("Đêm", "Ngày mai", "Hà"),
        "string8-874": ("สวัสดี", "จดหมาย", "มานะ"),
        "string8-932": ("件名", "本文", "送信者"),
        "string8-936": ("你好", "明天见", "小明"),
        "string8-949": ("안녕하세요", "내일 만나요", "민수"),
        "string8-950": ("您好", "明天見", "小華"),
        "string8-65001": ("Olá 世界", "Amanhã 🌍", "João"),
    }
    ansi = ("ansi-14", "ansi-15")
    pages = ("pages", "external", "lzfu", "formatted", "long-rtf", "rtf-japanese")
    compressed = ("lzfu", "formatted", "long-rtf", "rtf-japanese")
    sizes = {
        "nodes-4096": (65, 4031, 64),
        "nodes-4097": (65, 4032, 64),
        "messages-4096": (65, 4096, 64),
        "folders-4096": (4096, 1, 0),
    }
    tables = ("tables", "matrices")
    counts = tuple(f"counts-{count}" for count in (256, 257, 512, 1024))
    legacy_names = (*NAMES, *ansi, *text_cases, *pages, *sizes, *tables, *counts, "contacts")
    names = (*legacy_names, "stream-1x128")
    over_limit = ("folders-4097", "messages-4097")
    rejected = (
        "threading-wrong-type", "invalid", "types", "unknown", "bad-ole",
        "ansi-bad-page", "ansi-bad-block", "ansi-v16",
        "string8-932-truncated", "string8-unknown", "rtf-truncated", "bad-page", "bad-rtf",
        *over_limit, "bad-recipient-table", "bad-attachment-table",
        "counts-1025",
    )
    check_corpus(fixtures, (*names, *rejected))
    regular = lab / "regular"
    subprocess.run([binary, "--json", "--home", regular, "--config", lab / "settings.toml",
                    "init", "--account", "pstlab", "--email", "pstlab@example.com"],
                   check=True, capture_output=True, timeout=30,
                   env={"HOME": str(lab), "PATH": "/usr/bin:/bin", "TMPDIR": str(lab)})
    account = regular / "pstlab.db"
    for name in names:
        source = lab / f"{name}.pst"
        shutil.copyfile(fixtures / source.name, source)
        source.chmod(0o600)
        digest = digest_file(source)
        scratch = lab / f"oracle-{name}"
        expected = oracle_read(oracle, source, scratch, True)
        report = run(archive, "import", source)
        assert report["sha256"] == digest, name
        if name in sizes:
            assert (report["folders"], report["messages"], report["attachments"]) == sizes[name], name
        db = archive / "pst.sqlite"
        with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as con:
            assert con.execute("PRAGMA user_version").fetchone() == (2,)
            row = con.execute("SELECT projection FROM sources WHERE digest=?", (digest,)).fetchone()
            assert row is not None, name
            actual = row[0].encode("utf-8")
            if name in compressed:
                expected = lzfu_reference(expected)
            if name == "threading":
                verify_threading(actual)
            if name in ansi:
                projection = json.loads(actual)
                messages = projection["messages"]
                assert [folder["name"] for folder in projection["folders"]] == [None, "Archive"]
                assert len(messages) == 35
                for i, message in enumerate(messages):
                    assert message["subject"] == f"ANSI {name[-2:]} synthetic {i}"
                    assert message["body"] == "Synthetic willow body"
                    assert message["sender_name"] == "sender@example.com"
                part, = [part for message in messages for part in message["attachments"]]
                assert part["long_name"] == "synthetic.bin"
                assert (scratch / "payloads").read_bytes() == bytes(range(256)) * 80
            if name in text_cases:
                message, = json.loads(actual)["messages"]
                assert (message["subject"], message["body"], message["sender_name"]) == text_cases[name], name
            if name == "string8-1252":
                recipient, = message["recipients"]
                assert (recipient["name"], recipient["email"]) == ("Inês €", "reader@example.com")
                part, = message["attachments"]
                assert part["short_name"] == part["long_name"] == "fatura-€.txt"
            if name in tables:
                verify_tables(name, actual, scratch / "payloads")
            if name in counts:
                with (scratch / "payloads").open("rb") as payloads:
                    verify_attachment_count(name, actual, payloads)
            difference = projection_difference(actual, expected)
            assert difference is None, (name, difference)
            compare_chunks(con, digest, "original", source)
            compare_chunks(con, digest, "payloads", scratch / "payloads")
        before = digest_file(db)
        assert run(archive, "import", source) == report
        assert digest_file(db) == before, name
        saved = run(regular, "archive", source)
        assert saved["sha256"] == digest
        with sqlite3.connect(account.as_uri() + "?mode=ro", uri=True) as con:
            rows = con.execute("SELECT raw_json FROM messages WHERE archive_key GLOB ?",
                               (f"pst:pstlab/{digest}/*",))
            messages = [json.loads(row[0]) for row in rows]
            reference = json.loads(expected)
            assert len(messages) == saved["messages"] == len(reference["messages"])
            compare_archive_messages(con, digest, messages, reference, scratch / "payloads")
            compare_chunks(con, digest, "original", source)
        assert run(regular, "archive", source) == saved
        print(f"{name}: projection, source bytes, payloads and replay match", flush=True)

    for name in rejected:
        source = lab / f"{name}.pst"
        shutil.copyfile(fixtures / source.name, source)
        source.chmod(0o600)
        before = digest_file(archive / "pst.sqlite")
        run(archive, "import", source, reject=True)
        assert digest_file(archive / "pst.sqlite") == before
        if name in over_limit:
            saved = run(regular, "archive", source)
            assert saved["folders" if name == "folders-4097" else "messages"] == 4097
        else:
            before = digest_file(account)
            run(regular, "archive", source, reject=True)
            assert digest_file(account) == before, name
    assert run(archive, "search", "Delta") and not run(archive, "search", "absenttoken987")

    legacy = lab / "legacy"
    legacy.mkdir(mode=0o700)
    db = legacy / "pst.sqlite"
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
    for name in legacy_names:
        source = lab / f"{name}.pst"
        expected = oracle_read(oracle, source, lab / f"oracle-legacy-{name}", False)
        if name in compressed:
            expected = lzfu_reference(expected)
        report = run(legacy, "import", source)
        with sqlite3.connect(db.as_uri() + "?mode=ro", uri=True) as con:
            assert con.execute("PRAGMA user_version").fetchone() == (1,)
            original, projection = con.execute(
                "SELECT original, projection FROM sources WHERE digest=?", (digest_file(source),)
            ).fetchone()
            assert original == source.read_bytes()
            if name == "threading":
                verify_threading(projection)
            if name in counts:
                verify_attachment_count(name, projection)
            difference = projection_difference(projection.encode("utf-8"), expected)
            assert difference is None, ("legacy", name, difference)
        before = digest_file(db)
        assert run(legacy, "import", source) == report
        assert digest_file(db) == before
    for name in (*rejected, "stream-1x128"):
        before = digest_file(db)
        run(legacy, "import", lab / f"{name}.pst", reject=True)
        assert digest_file(db) == before
    for target in (archive, legacy):
        assert [hit["subject"] for hit in run(target, "search", "leaf")] == ["Leaf report"]
        with sqlite3.connect((target / "pst.sqlite").as_uri() + "?mode=ro", uri=True) as con:
            for name, (_, count, _) in sizes.items():
                digest = digest_file(lab / f"{name}.pst")
                assert con.execute(
                    "SELECT count(*) FROM records r JOIN terms t ON t.rowid=r.pk "
                    "WHERE r.source=? AND t.body='lab sample'", (digest,)
                ).fetchone() == (count,), name
        assert {hit["subject"] for hit in run(target, "search", "marigold")} == set(counts)
        assert {hit["subject"] for hit in run(target, "search", "sequoia")} == set(tables)
        for word, expected_names in {
            "magnolia": {"pages"}, "zephyr": {"external"}, "sapphire": {"long-rtf"},
            "harbor": {"formatted"}, "cobalt": {"formatted", "lzfu"},
            "hiddenfont": set(), "skipmarker": set(),
        }.items():
            assert {hit["subject"] for hit in run(target, "search", word)} == expected_names, word
        for name in ansi:
            digest = digest_file(lab / f"{name}.pst")
            hits = run(target, "search", f"ANSI {name[-2:]}")
            assert {hit["subject"] for hit in hits if hit["source"] == digest} == {
                f"ANSI {name[-2:]} synthetic {i}" for i in range(35)
            }
        for term in ("preço", "amanhã", "joão"):
            expected_subjects = {"Preço € café"}
            if term != "preço":
                expected_subjects.add("Olá 世界")
            assert {hit["subject"] for hit in run(target, "search", term)} == expected_subjects, term
        for subject, body, sender in text_cases.values():
            for term in (subject.split()[0], body.split()[0], sender.split()[0]):
                assert subject in {hit["subject"] for hit in run(target, "search", term)}, term
        assert [hit["subject"] for hit in run(target, "search", "東京")] == ["rtf-japanese"]
    assert run(legacy, "search", "Delta")
    print(f"PST comparison v1: {len(names)} streamed and {len(legacy_names)} inline imports matched libpff. "
          f"{len(rejected)} refusals per layout, inline size limit, replay and search passed.")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 4:
        raise SystemExit("Usage: python3 verify-pst-parity.py NATIVE_BINARY ORACLE_DIR FIXTURES")
    binary, oracle, fixtures = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="mailcrawl-p10.") as temp:
        verify(binary, oracle, fixtures, Path(temp))

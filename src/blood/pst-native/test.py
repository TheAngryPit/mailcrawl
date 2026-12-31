#!/usr/bin/env python3
"""Behavior tests using only the approved synthetic PST fixture directory."""
import base64
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading

if not __debug__:
    raise SystemExit("Keep assertions enabled")

HERE = Path(__file__).resolve().parent
FIXTURES = Path(sys.argv[2])
BINARY = sys.argv[1]
MESSAGE = re.compile(r'^message (\d+) (\d+) parent_attachment=(\d+) slot=(\d+) attachments=(\d+) subject=(null|"(?:\\.|[^"\\])*") body=(null|"(?:\\.|[^"\\])*")$')
PART = re.compile(r'^attachment (\d+) (\d+) (\d+) method=1 size=(\d+) sha256=([0-9a-f]{64}) payload_base64=([A-Za-z0-9+/=]+)$')


def run(path, grant=None, json_mode=False, stream=False, boundary=False):
    binary = Path(BINARY).resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp).resolve()
        result = subprocess.run([
            "/usr/bin/sandbox-exec", "-D", f"PROGRAM={binary}",
            "-D", f"LIBRARY={binary.parent / 'libpff/lib'}",
            "-D", f"INPUT={(grant or path).absolute()}",
            "-D", f"SCRATCH={scratch}", "-f", HERE / "fixture.sb", binary, *(["--stream"] if stream else ["--json"] if json_mode else []), path
        ], env={"TMPDIR": str(scratch)}, capture_output=True, check=False, timeout=30)
        assert result.returncode in (0, 1), result
        if boundary:
            assert result.returncode == 0, result.stderr
            payload = scratch / "payloads"
            message, = json.loads(result.stdout)["messages"]
            part, = message["attachments"]
            assert part["method"] == 1 and part["payload_offset"] == 0
            assert part["payload_base64"] is None
            assert part["size"] == payload.stat().st_size == 128 * 1048576 + 4
            digest = hashlib.sha256()
            with payload.open("rb") as f:
                for chunk in iter(lambda: f.read(262144), b""):
                    digest.update(chunk)
            assert digest.hexdigest() == part["sha256"] == "eea98a3782d5a275f9cad5b34d376e8688227bd723fffc96602dbf583ead49d0"
            payload.unlink()
        elif stream and result.returncode == 0:
            payload = scratch / "payloads"
            assert payload.stat().st_mode & 0o777 == 0o600
            doc = json.loads(result.stdout)
            parts = [a for m in doc["messages"] for a in m["attachments"] if a["method"] in (1, 6)]
            with payload.open("rb") as f:
                for part in sorted(parts, key=lambda a: (a["payload_offset"], a["size"])):
                    assert part["payload_base64"] is None and f.tell() == part["payload_offset"]
                    data = f.read(part["size"])
                    assert len(data) == part["size"] and hashlib.sha256(data).hexdigest() == part["sha256"]
                    part["payload_base64"] = base64.b64encode(data).decode()
                    del part["payload_offset"]
                assert not f.read(1)
            assert doc == json.loads(run(path, json_mode=True).stdout)
            payload.unlink()
        assert not list(scratch.iterdir())
        return result


def accepted(name, digest):
    path = FIXTURES / (name + '.pst')
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    a, b = run(path), run(path)
    assert a.returncode == b.returncode == 0, (name, a.stderr)
    assert a.stdout == b.stdout
    lines = a.stdout.decode().splitlines()
    assert lines[0] == 'fixture_sha256 ' + digest
    assert lines[1] == 'partial_projection no_mime html_rtf_headers_not_inspected'
    messages, parts = {}, {}
    for line in lines[2:]:
        m = MESSAGE.fullmatch(line)
        p = PART.fullmatch(line)
        if m:
            folder, mid = int(m[1]), int(m[2])
            assert (folder, mid) not in messages
            messages[folder, mid] = (json.loads(m[6]), json.loads(m[7]))
        elif p:
            data = base64.b64decode(p[6], validate=True)
            assert len(data) == int(p[4]) and hashlib.sha256(data).hexdigest() == p[5]
            parts.setdefault((int(p[1]), int(p[2])), []).append((len(data), p[5]))
        elif line.startswith('attachment '):
            assert line.endswith('method=5 status=embedded_object_partial')
        else:
            assert line.startswith('folder '), line
    return lines, messages, parts


def check_manifest(name, digest, manifest_name):
    _, messages, parts = accepted(name, digest)
    manifest = json.loads((FIXTURES / manifest_name).read_text())
    assert manifest['sha256'] == digest
    assert len(messages) == len(manifest['records'])
    for r in manifest['records']:
        key = (r['folder'], r.get('mid', r.get('message')))
        assert messages[key][1] == r['body'], key
        expected = r.get('parts')
        if expected is None:
            expected = [] if r['size'] is None else [{'size':r['size'], 'sha256':r['sha256']}]
        assert sorted(parts.get(key, [])) == sorted((x['size'], x['sha256']) for x in expected), key


def check_contacts():
    path = FIXTURES / "contacts.pst"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == "909c850d2853efda73df4e6f0542b7a13760e67f5c1c153b7ce561bacb13646d"
    result = run(path, json_mode=True)
    assert result.returncode == 0, result.stderr
    message, = json.loads(result.stdout)["messages"]
    assert message["sender_email"] == "sender@example.com"
    assert message["headers"] == "From: sender@example.com\r\nTo: reader@example.com\r\n"
    assert [(r["type"], r["smtp"]) for r in message["recipients"]] == [
        (1, "reader@example.com"), (2, "copy@example.com"), (3, "hidden@example.com")]
    part, = message["attachments"]
    assert base64.b64decode(part["payload_base64"], validate=True) == b"sample"
    refused = run(path, grant=FIXTURES / "not-granted.pst", json_mode=True)
    assert refused.returncode == 1 and not refused.stdout
    assert run(path, stream=True).returncode == 0
    print("Synthetic headers, recipient rows, attachment and sandbox refusal passed")


def check_attachment_methods():
    hashes = {
        'references': '418348e4f66e12103e42c35718fa8d0eddbcd98c0a3c7cf98803e19a13de395c',
        'empty': 'b7bb0b51b6805867a1dec8e8a6bee95ff38b32a97350091557f23c3233147da0',
        'ole': '9f5c662599fd69d4a3085cbc7163694efc4d553b50861511b7407cbd12acfe28',
        'unknown': '9b12efe804ce25a7a6712e9235a344dc79da5a8376ba51e97d6094c048802d66',
        'bad-ole': '12cb10acdad888c221fbf1716fe37594d9f47eea0dc6fb636da2b505a13a0813',
    }
    for name, digest in hashes.items():
        path = FIXTURES / (name + '.pst')
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
        for json_mode in (False, True):
            result = run(path, json_mode=json_mode)
            if name in ('unknown', 'bad-ole'):
                assert result.returncode == 1 and not result.stdout
                continue
            assert result.returncode == 0, (name, json_mode, result.stderr)
            if not json_mode:
                continue
            doc = json.loads(result.stdout)
            parts = [a for m in doc['messages'] for a in m['attachments']]
            if name == 'references':
                assert [a['method'] for a in parts] == [2, 3, 4, 7]
                for part in parts:
                    assert part['reference_path'] == 'https://example.com/never-fetch'
                    assert all(part[k] is None for k in ('size', 'sha256', 'payload_base64'))
            else:
                part, = parts
                expected = b'' if name == 'empty' else b'Synthetic opaque object bytes'
                assert part['method'] == (1 if name == 'empty' else 6)
                data = base64.b64decode(part['payload_base64'], validate=True)
                assert data == expected and part['size'] == len(expected)
                assert part['sha256'] == hashlib.sha256(expected).hexdigest()
    print('Synthetic references, empty by-value, opaque object and refusals passed')


def main():
    if sys.argv[3:] == ["--boundary-only"]:
        path = FIXTURES / "stream-1x128.pst"
        run(path, stream=True, boundary=True)
        refused = run(path, json_mode=True)
        assert refused.returncode == 1 and not refused.stdout
        print("128 MiB plus four bytes streamed with matching SHA-256. Inline mode refused.")
        return
    if sys.argv[3:] == ["--formats-only"]:
        check_attachment_methods()
        return
    if sys.argv[3:] == ["--contacts-only"]:
        check_contacts()
        return
    assert len(sys.argv) == 3
    check_attachment_methods()
    denied = run(FIXTURES / "alpha-synthetic.pst", grant=FIXTURES / "bodies.pst")
    assert denied.returncode == 1 and not denied.stdout, "fixture outside the granted path was read"
    alpha = '5feddaa3c98875b9d128995071b3b299c2861b316543bb45e35c6a6385f8e15f'
    assert run(FIXTURES / "alpha-synthetic.pst", stream=True).returncode == 0
    lines, messages, parts = accepted('alpha-synthetic', alpha)
    projection = run(FIXTURES / 'alpha-synthetic.pst', json_mode=True)
    assert projection.returncode == 0, projection.stderr
    doc = json.loads(projection.stdout)
    assert doc['sha256'] == alpha and doc['coverage'] == 'recipient_rows_partial_no_mime'
    assert all(isinstance(f[k], int) for f in doc['folders'] for k in ('id', 'parent', 'messages'))
    for message in doc['messages']:
        assert all(isinstance(message[k], int) for k in ('folder', 'id', 'parent_attachment', 'slot'))
        assert (message['subject'], message['body']) == messages[message['folder'], message['id']]
        for part in message['attachments']:
            if part['method'] == 1:
                data = base64.b64decode(part['payload_base64'], validate=True)
                assert len(data) == part['size'] and hashlib.sha256(data).hexdigest() == part['sha256']
            else:
                assert part['method'] == 5 and part['payload_base64'] is None
                assert any(m['parent_attachment'] == part['id'] for m in doc['messages'])
    paths = [m['path'] for m in doc['messages']]
    assert len(paths) == len(set(paths))
    for m in doc['messages']:
        if m['parent_path'] is not None:
            parent = next(p for p in doc['messages'] if p['path'] == m['parent_path'])
            assert any(a['id'] == m['parent_attachment'] and m['path'] == parent['path'] + '/' + str(a['slot']) for a in parent['attachments'])
    for name in ('bodies', 'folders', 'batch'):
        result = run(FIXTURES / (name + '.pst'), json_mode=True)
        assert result.returncode == 0, (name, result.stderr)
        if name == 'bodies':
            body_doc = json.loads(result.stdout)
            html = next(m for m in body_doc['messages'] if m['id'] == 131108)
            rtf = next(m for m in body_doc['messages'] if m['id'] == 131140)
            assert hashlib.sha256(base64.b64decode(html['html_base64'], validate=True)).hexdigest() == 'a55fa2fa7261cc368357ea70c5b076501b3c8244629c5658cf904a99c90ceb72'
            assert rtf['rtf_status'] == 'mela'
            assert hashlib.sha256(base64.b64decode(rtf['rtf_base64'], validate=True)).hexdigest() == '0f2f8fd595935568b95d0b3a52b719f7529e0fb9af22bc38bbac3648b58fc429'
            assert hashlib.sha256(base64.b64decode(rtf['rtf_compressed_base64'], validate=True)).hexdigest() == 'fba65beb4fdc987d82904f092e395001018aef06b43afdab9f9eacad04e141e4'
    for name in ('invalid', 'types'):
        rejected = run(FIXTURES / (name + '.pst'), json_mode=True)
        assert rejected.returncode != 0 and not rejected.stdout
    assert '\n'.join(line.split(' payload_base64=')[0] for line in lines) + '\n' == (HERE / 'expected-alpha.txt').read_text()
    assert len(messages) == 4 and sum(map(len, parts.values())) == 4
    check_manifest('folders', 'b72efebedd8cc039b727af1fd14aa7eb1120419a6c7af520117d9f9c11990a90', 'expected.json')
    check_manifest('batch', '4185c3b6913966f6207b6b772c83d09f99a7e6d6a7f29ef7cd42c069c17fd588', 'batch.json')
    _, messages, _ = accepted('bodies', '10c839db8bc95f04699437ebbd28e463ed979ac939d7aa07fb9f0a7ccc0743b0')
    assert len(messages) == 2 and all(body is None for _, body in messages.values())
    for name, digest in (
        ('invalid', '801bab7dd81398a643fdfd8592e7e68eef5f846d982cfa7025cdfa4f1f911934'),
        ('types', 'c8cb872b681c79bcdb00d81cb3a2ad98ad60be2f4382c72dae4f3c9549941abc'),
    ):
        path = FIXTURES / (name + '.pst')
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
        result = run(path)
        assert result.returncode != 0 and not result.stdout, name
    with tempfile.TemporaryDirectory(prefix='pst-native-check-') as d:
        d = Path(d)
        bad = d / 'bad.pst'
        data = bytearray((FIXTURES / 'alpha-synthetic.pst').read_bytes())
        data[0] ^= 1
        bad.write_bytes(data)
        result = run(bad)
        assert result.returncode != 0 and not result.stdout
        link = d / 'link.pst'
        link.symlink_to(FIXTURES / 'alpha-synthetic.pst')
        result = run(link)
        assert result.returncode != 0 and not result.stdout
        race = d / 'race.pst'
        clean = (FIXTURES / 'alpha-synthetic.pst').read_bytes()
        race.write_bytes(clean)
        expected = run(FIXTURES / 'alpha-synthetic.pst').stdout
        stop = threading.Event()
        changed = [0]
        def mutate():
            with race.open('r+b', buffering=0) as f:
                while not stop.is_set():
                    f.seek(0)
                    f.write(bytes([clean[0] ^ (changed[0] & 1)]))
                    changed[0] += 1
        thread = threading.Thread(target=mutate)
        thread.start()
        try:
            before = changed[0]
            accepted_count = 0
            refused_count = 0
            for _ in range(10):
                result = run(race)
                if result.returncode == 0:
                    assert result.stdout == expected
                    accepted_count += 1
                else:
                    assert not result.stdout
                    refused_count += 1
            assert changed[0] > before
            print(f'concurrent mutation: {accepted_count} exact projections, {refused_count} refusals')
        finally:
            stop.set()
            thread.join()
    result = subprocess.run([BINARY], capture_output=True, check=False, timeout=30)
    assert result.returncode != 0 and not result.stdout
    print('four synthetic fixtures, restored attachment bytes, concurrent mutation, malformed and refusal cases passed')


if __name__ == '__main__':
    main()

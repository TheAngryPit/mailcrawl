"""Measure real CLI media retrieval using only disposable synthetic examples."""
from email.message import EmailMessage
import ctypes as C
import hashlib
import sqlite3
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'eg2-lab'))
from bench_support import footprint, normal

lib = C.CDLL('/usr/lib/libproc.dylib')
LIMIT = 3 * 1024**3
SAMPLES = ('voice1.wav', 'voice2.wav', 'music1.wav', 'music2.wav', 'video1.mp4', 'video2.mp4')


def descendants(pid):
    pending = [pid]
    seen = set()
    while pending:
        parent = pending.pop()
        if parent in seen:
            continue
        seen.add(parent)
        ids = (C.c_int * 128)()
        result = lib.proc_listchildpids(parent, ids, C.sizeof(ids))
        if result < 0:
            try:
                os.kill(parent, 0)
            except ProcessLookupError:
                continue
            raise RuntimeError('Unable to list live child processes')
        pending.extend(child for child in ids if child > 1 and child not in seen)
    return seen


def run(args, root, env, timeout=180):
    if not normal():
        raise RuntimeError('Memory pressure is elevated before starting the command')
    start = time.monotonic()
    peak = 0
    samples = 0
    max_processes = 0
    incomplete_samples = 0
    # Files avoid deadlock if a command produces more than a pipe can buffer.
    with tempfile.TemporaryFile(dir=root) as out, tempfile.TemporaryFile(dir=root) as err:
        with subprocess.Popen(args, cwd=root, env=env, stdout=out, stderr=err,
                              start_new_session=True) as proc:
            try:
                while proc.poll() is None:
                    live = descendants(proc.pid)
                    sizes = [footprint(pid) for pid in live]
                    positive = [size for size in sizes if size > 0]
                    if len(positive) < len(sizes):
                        incomplete_samples += 1
                    if positive:
                        samples += 1
                        peak = max(peak, sum(positive))
                        max_processes = max(max_processes, len(positive))
                    if not normal() or sum(positive) >= LIMIT or time.monotonic()-start >= timeout:
                        raise RuntimeError('Benchmark stopped by pressure, memory or time limit')
                    time.sleep(.025)
                out.seek(0)
                err.seek(0)
                output, errors = out.read(), err.read()
                if proc.returncode:
                    raise RuntimeError(f'CLI exit {proc.returncode}: {output[:300]!r} {errors[:300]!r}')
                result = json.loads(output)
            finally:
                if proc.poll() is None:
                    os.killpg(proc.pid, signal.SIGTERM)
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        os.killpg(proc.pid, signal.SIGKILL)
                        proc.wait(timeout=5)
    return result, dict(seconds=time.monotonic()-start, peak_bytes=peak,
                        samples=samples, incomplete_samples=incomplete_samples, max_processes=max_processes)


def test(root, binary, data):
    scratch = root / 'scratch'
    scratch.mkdir(mode=0o700)
    config = root / 'settings.toml'
    archive = root / 'archive'
    env = dict(PATH='/usr/bin:/bin', HOME=str(root), TMPDIR=str(root), HF_HUB_OFFLINE='1',
               MAILCRAWL_VLM_SCRATCH=str(scratch))
    for key in ('MAILCRAWL_VLM_MODEL', 'MAILCRAWL_VLM_PYTHON', 'MAILCRAWL_VLM_PACKAGES',
                'MAILCRAWL_TEST_METALLIB'):
        if key in os.environ:
            env[key] = os.environ[key]
    def command(*args):
        return [str(binary), '--json', '--home', str(archive), '--config', str(config),
                *map(str,args), '--account', 'personal']
    def cli(*args):
        return run(command(*args), root, env)

    cli('init', '--email', 'owner@example.com')
    config.write_text(config.read_text() + '\n[inference]\nembeddings=true\nsearch-embedding=true\n')
    mbox = root / 'examples.mbox'
    with mbox.open('wb') as out:
        for i, name in enumerate(SAMPLES):
            msg = EmailMessage()
            msg['X-GM-THRID'] = str(5010+i)
            msg['X-GM-MSGID'] = str(6010+i)
            msg['Message-ID'] = f'<sample{i}@example.com>'
            msg['From'] = 'sender@example.com'
            msg['To'] = 'owner@example.com'
            msg['Subject'] = 'Synthetic attachment'
            msg['Date'] = 'Thu, 02 Jan 2020 10:00:00 +0000'
            msg.set_content('Attached synthetic sample.')
            suffix = 'wav' if name.endswith('.wav') else 'mp4'
            msg.add_attachment((data/name).read_bytes(), maintype='audio' if suffix=='wav' else 'video',
                               subtype=suffix, filename=f'attachment.{suffix}')
            msg.set_boundary(f"synthetic-vlm-{i}")
            out.write(b'From sender@example.com Thu Jan 02 10:00:00 +0000 2020\n')
            out.write(msg.as_bytes())
            out.write(b'\n')
    imported, import_stats = cli('import', 'mbox', mbox, '--export-attachments')
    assert imported['n_new'] == len(SAMPLES), imported
    database, = archive.rglob("*.db")
    conn = sqlite3.connect(database.as_uri()+"?mode=ro", uri=True)
    try:
        by_hash = dict(conn.execute("SELECT file_sha256,gmail_thread_id FROM attachments JOIN messages USING(msg_pk) JOIN threads USING(thread_pk)"))
    finally:
        conn.close()
    expected = [by_hash[hashlib.sha256((data/name).read_bytes()).hexdigest()] for name in SAMPLES]
    assert len(set(expected)) == len(SAMPLES)
    if os.getenv('MAILCRAWL_VLM_PREPARE_ONLY') == '1':
        return {'imported': imported['n_new'], 'import': import_stats}

    if os.getenv("MAILCRAWL_VLM_CHECK_INTEGRITY") == "1":
        def assert_refused(expected_error):
            p = subprocess.run(command("embed", "--embedder", "mlx-vlm"), env=env,
                               cwd=root, capture_output=True, timeout=15)
            assert p.returncode and expected_error in p.stdout, p.stdout[:250]
            conn = sqlite3.connect(database.as_uri()+"?mode=ro", uri=True)
            try:
                assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name='blood_vector_identity'").fetchall()
            finally:
                conn.close()

        audio = (data/SAMPLES[0]).read_bytes()
        blob = archive/"attachments"/hashlib.sha256(audio).hexdigest()
        hidden = root/"held"
        blob.rename(hidden)
        try:
            assert_refused(b"--export-attachments")
            blob.write_bytes(bytes(len(audio)))
            assert_refused(b"digest mismatch")
        finally:
            hidden.replace(blob)
        assert cli("embed", "--embedder", "mlx-vlm")[0]["embedded"] == 6
        extra = EmailMessage()
        extra["From"] = "extra@example.com"
        extra["To"] = "owner@example.com"
        extra["Subject"] = "Combined attachment"
        extra["Message-ID"] = "<extra@example.com>"
        extra["Date"] = "Thu, 02 Jan 2020 11:00:00 +0000"
        extra.set_content("Synthetic example.")
        for name, kind, subtype in (("voice1.wav","audio","wav"),("video2.mp4","video","mp4"),
                                    ("voice2.wav","audio","wav"),("image.png","image","png")):
            extra.add_attachment((data/name).read_bytes(), maintype=kind, subtype=subtype, filename=name)
        mixed = root/"extra.mbox"
        mixed.write_bytes(b"From extra@example.com Thu Jan 02 11:00:00 +0000 2020\n"+extra.as_bytes()+b"\n")
        assert cli("import","mbox",mixed,"--export-attachments")[0]["n_new"]==1
        indexed, stats = cli("embed","--embedder","mlx-vlm")
        assert indexed["embedded"]==1
        conn = sqlite3.connect(database.as_uri()+"?mode=ro", uri=True)
        try:
            assert conn.execute("SELECT sum(image_count) FROM blood_vector_freshness").fetchone()==(1,)
            assert conn.execute("SELECT count(*) FROM blood_vector_freshness").fetchone()==(7,)
            images = conn.execute("SELECT vectors FROM vec_image_vector_chunks00 ORDER BY rowid LIMIT 1").fetchone()[0]
            search = conn.execute("SELECT vectors FROM vec_search_vector_chunks00 ORDER BY rowid LIMIT 1").fetchone()[0]
            assert images[:3072] != search[6*3072:7*3072]
        finally:
            conn.close()
        assert cli("embed","--embedder","mlx-vlm")[0]["embedded"]==0
        assert not list(scratch.iterdir())
        return dict(missing_refused=True, corrupt_refused=True, rollback=True,
                    mixed_incremental=1, image_distinct=True, unchanged=0, mixed_stats=stats)

    indexed, index_stats = cli('embed', '--embedder', 'mlx-vlm')
    assert indexed['embedded'] == len(SAMPLES), indexed
    noop, noop_stats = cli('embed', '--embedder', 'mlx-vlm')
    assert noop['embedded'] == 0, noop
    queries = json.loads((data/'queries.json').read_text())
    assert len(queries) == len(SAMPLES)
    rankings = []
    for i, query in enumerate(queries):
        result, stats = cli('search', query, '--semantic', '--embedder', 'mlx-vlm',
                            '--keyword-weight', '0', '--vec-weight', '1', '--k', '6')
        ids = [hit['gmail_thread_id'] for hit in result['hits']]
        assert sorted(ids) == sorted(expected)
        rankings.append(dict(query=query, expected=SAMPLES[i], order=[SAMPLES[expected.index(x)] for x in ids],
                             top1=bool(ids and ids[0] == expected[i]), **stats))
    assert not list(scratch.iterdir())
    return dict(imported=imported['n_new'], indexed=indexed['embedded'],
                unchanged=noop['embedded'], import_stats=import_stats, index_stats=index_stats,
                noop_stats=noop_stats, rankings=rankings,
                top1=sum(item['top1'] for item in rankings))


if __name__ == '__main__':
    if len(sys.argv) != 3 or not __debug__:
        raise SystemExit('Usage: python3 -B verify-vlm-media.py ABSOLUTE_BINARY ABSOLUTE_DATA_DIR')
    os.umask(0o077)
    binary, data = map(Path, sys.argv[1:])
    if not binary.is_absolute() or not data.is_absolute():
        raise SystemExit('Both paths must be absolute')
    with tempfile.TemporaryDirectory(prefix='mailcrawl-p10.vlm72.', dir='/private/tmp') as path:
        print(json.dumps(test(Path(path).resolve(), binary, data)), flush=True)

"""Verify v3 segment refusal, transactional rebuild failure, and v4 recovery."""
from email.message import EmailMessage
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import wave


def exercise(root, binary):
    archive, scratch, config = root / 'archive', root / 'scratch', root / 'settings.toml'
    scratch.mkdir(mode=0o700)
    env = {k: v for k, v in os.environ.items() if k.startswith('MAILCRAWL_VLM_')}
    if 'MAILCRAWL_TEST_METALLIB' in os.environ:
        env['MAILCRAWL_TEST_METALLIB'] = os.environ['MAILCRAWL_TEST_METALLIB']
    env.update(HOME=str(root), TMPDIR=str(root), PATH='/usr/bin:/bin', HF_HUB_OFFLINE='1',
               MAILCRAWL_VLM_SCRATCH=str(scratch))

    def cli(*args, fail=None):
        p = subprocess.run([str(binary), '--json', '--home', str(archive), '--config', str(config),
                            *map(str, args), '--account', 'personal'], cwd=root, env=env,
                           capture_output=True, timeout=180)
        if fail is not None:
            assert p.returncode != 0 and fail in (p.stdout + p.stderr).lower(), (p.returncode, p.stdout, p.stderr)
            return
        assert p.returncode == 0, (p.returncode, p.stdout, p.stderr)
        return json.loads(p.stdout)

    cli('init', '--email', 'owner@example.com')
    config.write_text(config.read_text() + '\n[inference]\nembeddings=true\nsearch-embedding=true\n')
    audio = root / 'sample.wav'
    with wave.open(str(audio), 'wb') as w:
        w.setparams((1, 2, 16000, 0, 'NONE', 'not compressed'))
        w.writeframes(bytes(32000))
    msg = EmailMessage()
    msg['From'], msg['To'] = 'sender@example.com', 'owner@example.com'
    msg['Message-ID'], msg['Subject'] = '<migration@example.com>', 'Synthetic sample'
    msg['Date'] = 'Thu, 02 Jan 2020 10:00:00 +0000'
    msg.set_content('Synthetic attachment.')
    msg.add_attachment(audio.read_bytes(), maintype='audio', subtype='wav', filename='sample.wav')
    mbox = root / 'sample.mbox'
    mbox.write_bytes(b'From sender@example.com Thu Jan 02 10:00:00 +0000 2020\n' + msg.as_bytes() + b'\n')
    assert cli('import', 'mbox', mbox, '--export-attachments')['n_new'] == 1
    embed = ('embed', '--embedder', 'mlx-vlm')
    assert cli(*embed)['embedded'] == 1
    db, = archive.rglob('*.db')
    with sqlite3.connect(db) as con:
        fingerprint, = con.execute('SELECT fingerprint FROM blood_vector_identity').fetchone()
        assert 'segments-v4@' in fingerprint, fingerprint
        assert con.execute('SELECT count(*) FROM blood_media_segments').fetchone()[0] > 0
        con.execute('ALTER TABLE blood_media_segments RENAME TO migration_v4')
        con.execute('CREATE TABLE blood_media_segments(thread_pk INTEGER NOT NULL,digest TEXT NOT NULL,kind INTEGER NOT NULL,ordinal INTEGER NOT NULL,embedding BLOB NOT NULL CHECK(length(embedding)=3072),PRIMARY KEY(thread_pk,digest,kind,ordinal)) WITHOUT ROWID')
        con.execute('INSERT INTO blood_media_segments SELECT thread_pk,digest,kind,ordinal,embedding FROM migration_v4')
        con.execute('DROP TABLE migration_v4')
        con.execute('UPDATE blood_vector_identity SET fingerprint=?', (fingerprint.replace('segments-v4@', 'segments-v3@'),))

    def snapshot():
        with sqlite3.connect(db) as con:
            names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND (name LIKE 'vec_%' OR name LIKE 'blood_vector_%' OR name='blood_media_segments') ORDER BY name")]
            return [(name, con.execute('SELECT sql FROM sqlite_master WHERE name=?', (name,)).fetchone()[0],
                     sorted(con.execute('SELECT * FROM "' + name + '"').fetchall(), key=repr))
                    for name in names if not con.execute('SELECT sql FROM sqlite_master WHERE name=?', (name,)).fetchone()[0].startswith('CREATE VIRTUAL TABLE')]

    before = snapshot()
    cli(*embed, fail=b'mismatch')
    assert snapshot() == before
    trap = root / 'fail-worker'
    trap.write_text('#!/bin/sh\nexit 19\n')
    trap.chmod(0o700)
    original_python = env.get('MAILCRAWL_VLM_PYTHON')
    env['MAILCRAWL_VLM_PYTHON'] = str(trap)
    cli(*embed, '--rebuild-vectors', fail=b'worker failed')
    assert snapshot() == before
    if original_python is None:
        del env['MAILCRAWL_VLM_PYTHON']
    else:
        env['MAILCRAWL_VLM_PYTHON'] = original_python
    assert cli(*embed, '--rebuild-vectors')['embedded'] == 1
    with sqlite3.connect(db) as con:
        assert con.execute('SELECT fingerprint FROM blood_vector_identity').fetchone()[0] == fingerprint
        rows = con.execute('SELECT start_ms,end_ms,length(embedding) FROM blood_media_segments').fetchall()
        assert rows and all(0 <= start < end and size == 3072 for start, end, size in rows), rows
    assert cli(*embed)['embedded'] == 0
    runs = int(os.getenv('MAILCRAWL_TEST_VLM_RUNS', '1'))
    assert 1 <= runs <= 32
    previous = None
    for _ in range(runs):
        result = cli('search', 'Synthetic', '--semantic', '--embedder', 'mlx-vlm',
                     '--keyword-weight', '0', '--vec-weight', '1', '--k', '1')
        assert result['hits'] and (previous is None or previous == result), result
        previous = result
    assert not list(scratch.iterdir())
    return dict(refused_v3=True, rollback_preserved=True, recovered_v4=True, segments=len(rows), noop=True, search=True, searches=runs)


if __name__ == '__main__':
    if len(sys.argv) != 2 or not __debug__ or not Path(sys.argv[1]).is_absolute():
        raise SystemExit('Usage: python3 -B verify-vlm-migration.py ABSOLUTE_BINARY')
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix='mailcrawl-p10.vlm-migration.', dir='/private/tmp') as directory:
        print(json.dumps(exercise(Path(directory).resolve(), Path(sys.argv[1]))), flush=True)

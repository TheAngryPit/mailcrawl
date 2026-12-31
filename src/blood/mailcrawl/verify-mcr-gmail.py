#!/usr/bin/env python3
"""Exercise the MCR1 Gmail adapter with generated --gmail-ids cedar mail only."""
import base64
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing


def sample(i):
    marker = hashlib.sha256(f"cedar:message:{i}".encode()).hexdigest()[:20]
    return (f"Mixed {i:05d} {marker}", f"Synthetic message {i} marker {marker}. Café and lantern.")


def mime(i):
    subject, body = sample(i)
    return (f"Message-ID: <mixed-{i}@example.com>\r\nFrom: sender@example.com\r\n"
            f"Subject: {subject}\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n{body}").encode()


def executor():
    verb, path, flag, payload = sys.argv[1:]
    request = json.loads(payload)
    assert (verb, flag, request['accountId']) == ('call', '--input', 'example-fixture')
    args = request['input']
    phase = Path('phase').read_text()
    ids = ['a1', 'a2', 'a3', 'a4'] + (['a5'] if phase == 'collision' else [])
    meta = {k: dict(id=k, threadId='be', labelIds=['INBOX'], internalDate='251000' if k == 'a1' else '250000') for k in ids}
    with open('calls', 'a') as log:
        print(path, args.get('messageFormat', ''), file=log)
    if path == 'tools.example_mail.search_threads':
        data = dict(threads=[] if phase == 'empty' else [dict(id='be')])
    elif path == 'tools.example_mail.get_thread':
        assert args['messageFormat'] == 'METADATA_ONLY'
        data = dict(id='be', messageCount=len(ids), messages=list(meta.values()))
    elif path == 'tools.example_mail.list_labels':
        data = dict(labels=[dict(labelId='INBOX', name='Inbox', labelType='SYSTEM')])
    else:
        assert path == 'tools.example_mail.get_message'
        key = args['messageId']
        i = dict(a1=3, a2=4, a3=5, a4=0, a5=3)[key]
        subject, body = sample(i)
        if key == 'a3':
            body += ' changed'
        if args['messageFormat'] == 'RAW':
            if key in ['a1', 'a5']:
                data = dict(meta[key], raw=base64.urlsafe_b64encode(mime(i)).decode())
            else:
                reply = dict(isError=True, content=[dict(type='text', text='INVALID_ARGUMENT RAW not supported')])
                print(json.dumps(dict(execution=dict(ok=True, value=dict(ok=True, value=reply)))))
                return
        else:
            assert args['messageFormat'] == 'FULL_CONTENT'
            data = dict(meta[key], originalMessageId=f'<mixed-{i}@example.com>', sender='sender@example.com',
                        subject=subject, plaintextBody=body)
            if key == 'a4':
                data['attachmentIds'] = ['external']
    print(json.dumps(dict(execution=dict(ok=True, value=dict(ok=True, value=dict(structuredContent=data))))))


def verify(exe, fixture, second, root):
    home = root / 'home'
    dbdir = root / 'db'
    home.mkdir()
    dbdir.mkdir()
    source = root / 'seed.pst'
    shutil.copyfile(fixture, source)
    adapter = root / 'executor'
    adapter.write_text('#!' + str(Path(sys.executable).resolve()) + ' -I\n' + Path(__file__).read_text())
    adapter.chmod(0o700)

    def cli(*args, reject=False):
        result = subprocess.run([exe, '--json', '--config', root / 'config.toml', '--home', dbdir, *args, '--account', 'pstlab'],
                                cwd=root, env={'HOME': str(home), 'PATH': '/usr/bin:/bin', 'TMPDIR': str(home)},
                                capture_output=True, timeout=60)
        assert result.returncode > 0 if reject else result.returncode == 0, (args[0], result.stderr[:300], result.stdout[:200])
        if not reject:
            return json.loads(result.stdout)

    def pst(action, *args):
        return subprocess.check_output([exe, 'pst', action, dbdir, *args], cwd=root, timeout=60,
                                       env={'HOME': str(home), 'PATH': '/usr/bin:/bin', 'TMPDIR': str(home)})

    def sync(phase, until, *extra, reject=False):
        (home / 'phase').write_text(phase)
        return cli('sync', '--executor', adapter, '--executor-account', 'example-fixture',
                   '--executor-namespace', 'tools.example_mail', '--until', str(until), *extra, reject=reject)

    def hits(i, *filters):
        return cli('search', sample(i)[0].split()[-1], *filters)['hits']

    cli('init', '--email', 'pstlab@example.com')
    original = json.loads(pst('pack', source))['sha256']
    source.unlink()
    assert sync('empty', 200, '--since', '100')['n_new'] == 0
    with closing(sqlite3.connect(dbdir / 'pstlab.db')) as db:
        def cursor():
            return json.loads(db.execute("SELECT value FROM cursors WHERE stream='gmail-mcp-sync'").fetchone()[0])['through']
        db.execute("""CREATE TRIGGER refusal BEFORE INSERT ON messages WHEN new.gmail_message_id='a2'
                      BEGIN SELECT RAISE(ABORT,'test rollback'); END""")
        db.commit()
        old = set((dbdir / 'mcr1').iterdir())
        sync('batch', 300, reject=True)
        assert cursor() == 200 and db.execute("SELECT count(*) FROM messages").fetchone() == (9,)
        assert set((dbdir / 'mcr1').iterdir()) == old
        db.execute('DROP TRIGGER refusal')
        db.commit()
        assert sync('batch', 300)['n_new'] == 4 and cursor() == 300
        rows = db.execute("""SELECT m.gmail_message_id, g.digest, b.kind, g.pst_pk IS NOT NULL, m.raw_json
                             FROM mcr_gmail g JOIN mcr1 b USING(digest) JOIN messages m USING(msg_pk)
                             ORDER BY m.gmail_message_id""").fetchall()
        assert [(k, kind, linked) for k, _, kind, linked, _ in rows] == [
            ('a1', 'eml', 1), ('a2', 'gmail-record', 1), ('a3', 'gmail-record', 0), ('a4', 'gmail-record', 0)], [(r[0], r[2], r[3]) for r in rows]
        assert db.execute("""SELECT body_text_raw IS NULL AND length(body_text)>0 FROM messages
                             WHERE msg_pk IN (SELECT pst_pk FROM mcr_gmail WHERE digest=?)""",
                          (rows[1][1],)).fetchone() == (1,)
        for k, digest, kind, _, record in rows:
            out = root / 'recovered'
            pst('restore', digest, out)
            assert out.read_bytes() == (mime(3) if kind == 'eml' else record.encode())
            out.unlink()
        assert not (dbdir / 'pstlab.raw').exists()
        assert [len(hits(i)) for i in [3, 4, 5, 0]] == [1, 1, 2, 2]
        assert hits(3)[0]['gmail_message_id'] == 'a1'
        assert hits(3, '--sender', 'Synthetic Sender')[0]['gmail_message_id'].startswith('pst:')
        (home / 'calls').write_text('')
        cli('sync', '--executor', adapter, '--executor-account', 'other-fixture',
            '--executor-namespace', 'tools.example_mail', '--until', '320', reject=True)
        assert not (home / 'calls').read_text() and cursor() == 300
        assert sync('batch', 300)['n_new'] == 0 and 'get_message' not in (home / 'calls').read_text()
        block = dbdir / 'mcr1' / db.execute("SELECT blocks FROM mcr1 WHERE digest=?", (rows[0][1],)).fetchone()[0]
        good = block.read_bytes()
        block.write_bytes(b'broken')
        sync('batch', 310, reject=True)
        assert cursor() == 300
        block.write_bytes(good)
        cli('forget', '--yes', reject=True)
        assert cursor() == 300
        config = root / 'config.toml'
        original_config = config.read_text()
        config.write_text(original_config + '\n[inference]\nembeddings=true\nsearch-embedding=true\nembedder="fake"\n')
        assert cli('embed')['embedded'] == 10
        assert cli('embed')['embedded'] == 0

        def semantic(term, *options):
            return cli('search', '--semantic', '--k', '10', term, *options)['hits']

        pst_id = db.execute("""SELECT m.gmail_message_id FROM messages m
                              JOIN mcr_gmail g ON g.pst_pk=m.msg_pk WHERE g.digest=?""",
                            (rows[0][1],)).fetchone()[0]
        for term in ('absentmarker', sample(3)[0].split()[-1]):
            ids = [row['gmail_message_id'] for row in semantic(term)]
            assert len(ids) == 9 and ids.count('a1') == 1 and pst_id not in ids, ids
        filtered = semantic('absentmarker', '--sender', 'Synthetic Sender')
        assert len(filtered) == 9 and pst_id in [row['gmail_message_id'] for row in filtered]
        config.write_text(original_config)
        assert sync('collision', 320)['n_new'] == 1 and len(hits(3)) == 3
        assert db.execute('SELECT count(*) FROM mcr1').fetchone() == (5,)
        assert db.execute('SELECT count(*) FROM messages').fetchone() == (14,)
        assert len(hits(4)) == 1
        shutil.copyfile(second, source)
        pst('pack', source)
        assert len(hits(4)) == 2
        assert db.execute('SELECT count(*) FROM mcr_gmail WHERE pst_pk IS NOT NULL').fetchone() == (0,)
        assert cursor() == 320
        pst('restore', original, root / 'recovered.pst')
        assert fixture.read_bytes() == (root / 'recovered.pst').read_bytes()
        assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
    print('PASS Gmail MCR1 rollback, RAW, FULL_CONTENT, links, vector and fused ranks, filters, conflicts, replay, collision and PST restore')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Assertions required')
    if Path(sys.argv[0]).name == 'executor':
        executor()
    else:
        os.umask(0o077)
        with tempfile.TemporaryDirectory(dir='/private/tmp', prefix='mailcrawl-p10.') as lab:
            verify(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]), Path(sys.argv[3]), Path(lab))

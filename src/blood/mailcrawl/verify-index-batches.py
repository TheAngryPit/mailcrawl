# SPDX-License-Identifier: MIT
"""Compare actual MailCrawl CLI indexing with disposable synthetic archives on macOS."""
import array
import ctypes as C
import json
import math
from pathlib import Path
import runpy
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

meter = runpy.run_path(str(Path(__file__).with_name('verify-api-volume.py')))
normal, footprint = meter['normal'], meter['footprint']


def vectors(root, n):
    db, = (root / 'archive').rglob('*.db')
    out = array.array('f')
    con = sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)
    try:
        for table in ('vec_classification', 'vec_search'):
            blob, = con.execute(f'SELECT vectors FROM {table}_vector_chunks00 ORDER BY rowid LIMIT 1').fetchone()
            assert len(blob) >= 3072*n
            out.frombytes(blob[:3072*n])
    finally:
        con.close()
    assert len(out) == n*1536
    for i in range(0, len(out), 768):
        assert math.isclose(math.hypot(*out[i:i+768]), 1, abs_tol=1e-4)
    return out


def fixture(binary, root, n, port):
    env = dict(PATH='/usr/bin:/bin', HOME=str(root), TMPDIR=str(root), HF_HUB_OFFLINE='1',
               MAILCRAWL_ENGINE_MODEL='mailcrawl-eg2-mlx8-v1', MAILCRAWL_ENGINE_PORT=str(port),
               MAILCRAWL_ENGINE_TOKEN=secrets.token_hex(32))
    config = root / 'settings.toml'

    def command(*args):
        return [binary, '--json', '--home', root / 'archive', '--config', config, *args, '--account', 'personal']

    def cli(*args):
        p = subprocess.run(command(*args), cwd=root, env=env, capture_output=True, timeout=30)
        assert not p.returncode, p.stdout[:250]
        return json.loads(p.stdout)

    cli('init', '--email', 'owner@example.com')
    config.write_text(config.read_text()+'\n[inference]\nembeddings=true\nsearch-embedding=true\n')
    mbox = root / 'test.mbox'
    with mbox.open('w') as f:
        for i in range(n):
            f.write(f"""From x@example.com Thu Jan 02 10:00:00 +0000 2020
X-GM-THRID: {1500+i}
X-GM-MSGID: {3500+i}
From: Sender <sender@example.com>
To: Owner <owner@example.com>
Subject: Orchid project {i}
Message-ID: <orchid{i}@example.com>
Date: Thu, 02 Jan 2020 10:00:00 +0000
Content-Type: text/plain; charset=UTF-8

Orchid garden seeds {i} for the next delivery. {'flower ' * (i%4)}

""")
    assert cli('import', 'mbox', mbox)['n_new'] == n
    return env, command, cli


def measure(binary, model, root, n):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    env, command, cli = fixture(binary, root, n, port)
    with subprocess.Popen([binary, 'serve-embeddings'], cwd=root,
                          env=dict(env, MAILCRAWL_MLX_MODEL=str(model))) as server:
        try:
            for _ in range(100):
                assert server.poll() is None
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=.5):
                        break
                except OSError:
                    time.sleep(.05)
            else:
                raise RuntimeError('listener unavailable')
            args = ('embed', '--embedder', 'api')
            peak = cli_peak = 0
            workers = set()
            start = time.monotonic()
            with subprocess.Popen(command(*args), cwd=root, env=env, stdout=subprocess.PIPE) as proc:
                try:
                    while proc.poll() is None:
                        ids = (C.c_int * 8)()
                        assert meter['lib'].proc_listchildpids(server.pid, ids, C.sizeof(ids)) >= 0
                        live = [pid for pid in ids if pid > 0]
                        assert len(live) <= 1
                        workers.update(live)
                        listener = footprint(server.pid)
                        client = footprint(proc.pid)
                        total = listener + client + sum(map(footprint, live))
                        assert listener and normal() and total < 3072*1024**2 and time.monotonic()-start < 180
                        peak = max(peak, total)
                        cli_peak = max(cli_peak, client)
                        time.sleep(.05)
                    output = proc.stdout.read()
                    assert not proc.returncode and json.loads(output)['embedded'] == n, output[:300]
                finally:
                    if proc.poll() is None:
                        proc.terminate()
            elapsed = time.monotonic()-start
            assert workers and cli_peak
            assert cli(*args)['embedded'] == 0
            print(json.dumps(dict(binary=binary.name, conversations=n, workers=len(workers),
                                  seconds=round(elapsed,3), peak_MiB=round(peak/2**20,2),
                                  client_MiB=round(cli_peak/2**20,2))), flush=True)
            return vectors(root, n)
        finally:
            server.terminate()
            server.wait(timeout=10)


if __name__ == '__main__':
    if not __debug__ or not normal():
        raise SystemExit('Requires assertions and normal pressure')
    n = int(sys.argv[2])
    assert 1 <= n <= 128
    ref = None
    for exe in sys.argv[3:]:
        with tempfile.TemporaryDirectory() as tmp:
            rows = measure(Path(exe).resolve(strict=True), Path(sys.argv[1]).resolve(strict=True), Path(tmp), n)
            if ref is None:
                ref = rows
            else:
                err = max(abs(a-b) for a, b in zip(ref, rows, strict=True))
                cos = min(sum(a*b for a,b in zip(ref[i:i+768],rows[i:i+768])) /
                          (math.hypot(*ref[i:i+768])*math.hypot(*rows[i:i+768]))
                          for i in range(0,len(ref),768))
                print(json.dumps(dict(max_abs=err, min_cosine=cos)), flush=True)

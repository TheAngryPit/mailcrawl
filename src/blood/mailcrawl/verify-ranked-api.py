# SPDX-License-Identifier: MIT
"""Compare semantic ranking and stored vectors on disposable synthetic archives."""
import ctypes as C
import http.client
import json
import math
import os
from pathlib import Path
import runpy
import secrets
import socket
import subprocess
import sys
import tempfile
import time

helpers = runpy.run_path(str(Path(__file__).with_name('verify-index-batches.py')))
meter, vectors = helpers['meter'], helpers['vectors']

TOPICS = (
    ('Garden', 'Seedlings need shade and compost before transplanting into raised beds.'),
    ('Travel', 'The train reservation includes a window seat and an overnight connection.'),
    ('Finance', 'Quarterly invoices and receipts await reconciliation before the ledger closes.'),
    ('Health', 'The clinic scheduled a follow-up appointment after reviewing laboratory results.'),
    ('Cooking', 'Simmer tomatoes with garlic and basil, then serve over pasta.'),
)
QUERIES = (
    'cultivating flowers outdoors',
    'railway journey tickets',
    'bookkeeping expenses payment',
    'medical consultation diagnostics',
    'italian dinner recipe',
    'vacation itinerary transport',
)


def fixture(binary, root, port, candidate):
    env = dict(PATH='/usr/bin:/bin', HOME=str(root), TMPDIR=str(root), HF_HUB_OFFLINE='1',
               MAILCRAWL_ENGINE_MODEL='mailcrawl-eg2-mlx8-v1', MAILCRAWL_ENGINE_PORT=str(port),
               MAILCRAWL_ENGINE_TOKEN=secrets.token_hex(32))
    if candidate:
        env['MAILCRAWL_MLX_OPTIMIZED'] = '1'
        if os.environ.get('MAILCRAWL_MLX_JIT') == '1':
            env['MAILCRAWL_MLX_JIT'] = '1'
    config = root / 'settings.toml'

    def command(*args):
        return [binary, '--json', '--home', root / 'archive', '--config', config,
                *args, '--account', 'personal']

    def cli(*args):
        result = subprocess.run(command(*args), cwd=root, env=env, capture_output=True, timeout=180)
        if result.returncode:
            raise RuntimeError((args, result.returncode, result.stdout[:500], result.stderr[:500]))
        return json.loads(result.stdout)

    cli('init', '--email', 'owner@example.com')
    config.write_text(config.read_text() + '\n[inference]\nembeddings=true\nsearch-embedding=true\n')
    mbox = root / 'test.mbox'
    with mbox.open('w') as f:
        for i in range(33):
            subject, body = TOPICS[i % len(TOPICS)]
            text = body + (' More details follow for this particular request.' * (i % 7))
            f.write(f'''From x@example.com Thu Jan 02 10:00:00 +0000 2020
X-GM-THRID: {1500+i}
X-GM-MSGID: {3500+i}
From: Sender <sender@example.com>
To: Owner <owner@example.com>
Subject: {subject} note {i}
Message-ID: <synthetic{i}@example.com>
Date: Thu, 02 Jan 2020 10:00:00 +0000
Content-Type: text/plain; charset=UTF-8

{text}

''')
    corpus = mbox.read_text().lower()
    for query in QUERIES:
        assert all(word not in corpus for word in query.lower().split()), query
    assert cli('import', 'mbox', mbox)['n_new'] == 33
    return env, command, cli


def measure(binary, model, root, candidate):
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    env, command, cli = fixture(binary, root, port, candidate)
    server_env = dict(env, MAILCRAWL_MLX_MODEL=str(model))
    if candidate and os.environ.get('MAILCRAWL_MLX_JIT') == '1':
        server_env['MAILCRAWL_MLX_JIT'] = '1'
    with (root / 'server.log').open('w+') as log:
        server = subprocess.Popen([binary, 'serve-embeddings'], cwd=root, env=server_env,
                                  stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 10
            while True:
                if server.poll() is not None or time.monotonic() >= deadline:
                    log.seek(0)
                    raise RuntimeError('listener unavailable: ' + log.read())
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=.5):
                        break
                except OSError:
                    time.sleep(.05)
            if candidate:
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
                try:
                    conn.request('POST', '/v1/embeddings', json.dumps(dict(
                        input='synthetic', model=env['MAILCRAWL_ENGINE_MODEL'])),
                        {'Content-Type': 'application/json',
                         'Authorization': 'Bearer ' + env['MAILCRAWL_ENGINE_TOKEN']})
                    assert conn.getresponse().status == 409
                finally:
                    conn.close()
            workers, peak = set(), 0
            start = time.monotonic()
            with subprocess.Popen(command('embed', '--embedder', 'api'), cwd=root, env=env,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
                try:
                    while proc.poll() is None:
                        if time.monotonic() - start > 180:
                            raise TimeoutError('indexing timed out')
                        ids = (C.c_int * 8)()
                        assert meter['lib'].proc_listchildpids(server.pid, ids, C.sizeof(ids)) >= 0
                        live = [pid for pid in ids if pid > 0]
                        workers.update(live)
                        peak = max(peak, meter['footprint'](server.pid) + meter['footprint'](proc.pid)
                                   + sum(map(meter['footprint'], live)))
                        time.sleep(.05)
                    out, err = proc.communicate()
                    if proc.returncode:
                        raise RuntimeError((proc.returncode, out[:500], err[:500]))
                    assert json.loads(out)['embedded'] == 33
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
            elapsed = time.monotonic() - start
            ranks = {}
            for query in QUERIES:
                hits = cli('search', query, '--semantic', '--k', '10', '--embedder', 'api')['hits']
                ranks[query] = [hit['gmail_message_id'] for hit in hits]
                assert len(ranks[query]) == len(set(ranks[query])) == 10, query
            idle = None
            if candidate:
                assert len(workers) == 1, workers
                time.sleep(2.9)
                ids = (C.c_int * 8)()
                assert meter['lib'].proc_listchildpids(server.pid, ids, C.sizeof(ids)) >= 0
                assert not any(ids), list(ids)
                idle = meter['footprint'](server.pid)/2**20
                assert idle > 0
                resumed = cli('search', QUERIES[0], '--semantic', '--k', '10', '--embedder', 'api')['hits']
                assert [hit['gmail_message_id'] for hit in resumed] == ranks[QUERIES[0]]
            print(json.dumps(dict(idle_MiB=idle, binary=str(binary), candidate=candidate, conversations=33,
                                  index_seconds=round(elapsed, 3), sampled_peak_MiB=round(peak/2**20, 2),
                                  observed_worker_pids=sorted(workers), rankings=ranks)), flush=True)
            return vectors(root, 33), ranks
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=10)


def main():
    if not __debug__ or not meter['normal']():
        raise SystemExit('Requires assertions and normal pressure')
    if len(sys.argv) != 4:
        raise SystemExit('usage: verify-ranked-api.py MODEL_DIR REFERENCE_BINARY CANDIDATE_BINARY')
    model, reference, candidate = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
    if not model.is_dir():
        raise SystemExit('MODEL_DIR must be a directory')
    results = []
    for binary, optimized in ((reference, False), (candidate, True)):
        with tempfile.TemporaryDirectory() as tmp:
            results.append(measure(binary, model, Path(tmp), optimized))
    (ref_vectors, ref_ranks), (new_vectors, new_ranks) = results
    max_abs = max(abs(a-b) for a, b in zip(ref_vectors, new_vectors, strict=True))
    min_cosine = min(sum(a*b for a, b in zip(ref_vectors[i:i+768], new_vectors[i:i+768])) /
                     (math.hypot(*ref_vectors[i:i+768]) * math.hypot(*new_vectors[i:i+768]))
                     for i in range(0, len(ref_vectors), 768))
    comparisons = {}
    for query in QUERIES:
        ref, new = ref_ranks[query], new_ranks[query]
        comparisons[query] = dict(top1_equal=ref[:1] == new[:1],
                                  top5_overlap=len(set(ref[:5]) & set(new[:5])),
                                  top5_order_equal=ref[:5] == new[:5],
                                  order_equal=ref == new)
    print(json.dumps(dict(max_abs=max_abs, min_cosine=min_cosine, comparisons=comparisons)), flush=True)
    assert min_cosine > .999 and all(row['order_equal'] for row in comparisons.values())


if __name__ == '__main__':
    main()

# SPDX-License-Identifier: MIT
"""macOS only. Exercise real local MLX with generated inputs and a disposable server."""
import ctypes as C
import http.client
import json
import math
import os
from pathlib import Path
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time

lib = C.CDLL('/usr/lib/libSystem.B.dylib')
MIB = 1024**2


def normal():
    level = C.c_int()
    size = C.c_size_t(C.sizeof(level))
    return lib.sysctlbyname(b'kern.memorystatus_vm_pressure_level', C.byref(level),
                            C.byref(size), None, 0) == 0 and level.value == 1


def footprint(pid):
    usage = (C.c_uint64 * 32)()
    return usage[9] if lib.proc_pid_rusage(pid, 2, C.byref(usage)) == 0 else 0


def sample(pid, done, failed, samples):
    while not done.is_set():
        ids = (C.c_int * 16)()
        n = lib.proc_listchildpids(pid, ids, C.sizeof(ids))
        parent = footprint(pid)
        children = [footprint(child) for child in ids if child > 0]
        total = parent + sum(children)
        if n < 0 or not parent or not normal() or total >= 3072 * MIB or len(children) > 1:
            failed.set()
            return
        samples.append((parent, total, bool(children)))
        done.wait(.05)


def run(port, env, server):
    samples, done, failed = [], threading.Event(), threading.Event()
    monitor = threading.Thread(target=sample, args=(server.pid, done, failed, samples))
    monitor.start()
    try:
        for _ in range(100):
            assert not failed.is_set() and server.poll() is None
            try:
                with socket.create_connection(('127.0.0.1', port), timeout=.5):
                    break
            except OSError:
                time.sleep(.05)
        else:
            raise RuntimeError('server not ready')
        offset = 0
        for count, width, words in [(1, 1, 12), (1, 8, 24), (1, 32, 24),
                                    (32, 32, 24), (2, 8, 256)]:
            times = []
            first = len(samples)
            for _ in range(count):
                assert not failed.is_set() and monitor.is_alive() and normal()
                texts = [f'task: search result | query: example.com {offset+i} ' +
                         'orchid garden team meeting ' * (words//4) for i in range(width)]
                payload = json.dumps(dict(model=env['MAILCRAWL_ENGINE_MODEL'], input=texts))
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=60)
                try:
                    start = time.monotonic()
                    conn.request('POST', '/v1/embeddings', payload,
                                 {'Content-Type': 'application/json',
                                  'Authorization': 'Bearer ' + env['MAILCRAWL_ENGINE_TOKEN']})
                    response = conn.getresponse()
                    data = response.read(MIB + 1)
                    times.append(time.monotonic()-start)
                    assert response.status == 200 and len(data) <= MIB, response.status
                    doc = json.loads(data)
                    assert doc['model'] == env['MAILCRAWL_ENGINE_MODEL']
                    assert len(doc['data']) == width
                    for i, item in enumerate(doc['data']):
                        v = item['embedding']
                        assert i == item['index'] and len(v) == 768
                        assert math.isclose(math.hypot(*v), 1, abs_tol=1e-4)
                finally:
                    conn.close()
                offset += width
                assert not failed.is_set() and monitor.is_alive()
            time.sleep(.15)
            phase = samples[first:]
            assert phase and any(x[2] for x in phase) and not phase[-1][2] and not failed.is_set()
            print(json.dumps(dict(requests=count, width=width, words=words, vectors=offset,
                  seconds=round(sum(times),3), per_s=round(count*width/sum(times),2),
                  median_s=round(statistics.median(times),3),
                  p95_s=round(sorted(times)[math.ceil(count*.95)-1],3),
                  samples=len(phase), peak_MiB=round(max(x[1] for x in phase)/MIB,2),
                  server_peak_MiB=round(max(x[0] for x in phase)/MIB,2),
                  idle_MiB=round(phase[-1][0]/MIB,2))), flush=True)
    finally:
        done.set()
        monitor.join()


if __name__ == '__main__':
    if not __debug__ or not normal():
        raise SystemExit('Requires assertions and normal pressure')
    with tempfile.TemporaryDirectory() as root:
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        env = dict(HOME=root, TMPDIR=root, PATH='/usr/bin:/bin', HF_HUB_OFFLINE='1',
                   MAILCRAWL_ENGINE_TOKEN=secrets.token_hex(32), MAILCRAWL_ENGINE_PORT=str(port),
                   MAILCRAWL_ENGINE_MODEL='mailcrawl-eg2-mlx8-v1',
                   MAILCRAWL_MLX_MODEL=str(Path(sys.argv[2]).resolve(strict=True)))
        with subprocess.Popen([Path(sys.argv[1]).resolve(strict=True), 'serve-embeddings'],
                              cwd=root, env=env) as server:
            try:
                run(port, env, server)
            finally:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=10)

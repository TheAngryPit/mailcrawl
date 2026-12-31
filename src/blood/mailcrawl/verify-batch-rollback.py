# SPDX-License-Identifier: MIT
"""Force an invalid final batch after the first 16 rows and verify full rollback."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import threading

lab = runpy.run_path(str(Path(__file__).with_name('verify-index-batches.py')))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        assert self.path == '/v1/embeddings'
        assert self.headers['Authorization'] == 'Bearer ' + self.server.token
        doc = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        width = len(doc['input'])
        self.server.calls.append(width)
        rows = [dict(index=i, embedding=[float(i+1)] + [0.] * 767) for i in range(width)]
        if self.server.bad and width == 2:
            rows.reverse()
        raw = json.dumps(dict(model=doc['model'], data=rows)).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Assertions required')
    with tempfile.TemporaryDirectory() as tmp, HTTPServer(('127.0.0.1', 0), Handler) as server:
        root = Path(tmp)
        env, command, cli = lab['fixture'](Path(sys.argv[1]).resolve(strict=True), root, 17, server.server_port)
        server.token = env['MAILCRAWL_ENGINE_TOKEN']
        server.calls = []
        server.bad = True
        t = threading.Thread(target=server.serve_forever)
        t.start()
        try:
            args = ('embed', '--embedder', 'api')
            p = subprocess.run(command(*args), cwd=root, env=env, capture_output=True, timeout=30)
            assert p.returncode > 0 and 'index' in json.loads(p.stdout)['detail'], (server.calls, p.stdout[:200])
            assert server.calls == [32, 2], server.calls
            server.bad = False
            assert cli(*args)['embedded'] == 17
            assert cli(*args)['embedded'] == 0
            assert server.calls == [32, 2, 32, 2], server.calls
            lab['vectors'](root, 17)
            print('PASS 32+2 inputs, out-of-order tail refused, 17 reindexed, zero on replay')
        finally:
            server.shutdown()
            t.join()

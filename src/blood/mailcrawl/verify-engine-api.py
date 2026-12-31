# SPDX-License-Identifier: MIT
"""Offline synthetic sync and embedding engine verification, using the native CLI."""
import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class Engine(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        if self.path != '/v1/embeddings':
            self.server.calls.append('redirected')
            self.send_error(404)
            return
        assert self.headers.get("Authorization") is None
        assert self.headers.get_content_type() == 'application/json'
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert set(body) == {'input', 'model'} and body['model'] == 'test-v1'
        assert isinstance(body['input'], str) and body['input']
        self.server.calls.append(body['input'].split(':')[0])
        mode = self.server.mode
        if mode == 'redirect':
            self.send_response(307)
            self.send_header('Location', '/redirected')
            self.end_headers()
            return
        vector = [1.0] + [0.0] * 767
        if mode == 'short':
            vector.pop()
        if mode == 'zero':
            vector[0] = 0.0
        data = json.dumps(dict(model='wrong' if mode == 'wrong' else 'test-v1',
                               data=[dict(index=0, embedding=vector)])).encode()
        self.send_response(503 if mode == 'offline' else 200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def verify(binary, root, server):
    config = root / 'settings.toml'
    home = root / 'home'
    home.mkdir()
    adapter = root / 'executor'
    adapter.write_text('#!' + str(Path(sys.executable).resolve()) + ' -I\n' +
                       Path(__file__).with_name('verify-mcr-gmail.py').read_text())
    adapter.chmod(0o700)
    env = dict(PATH='/usr/bin:/bin', HOME=str(home), TMPDIR=str(home), HF_HUB_OFFLINE='1',
               MAILCRAWL_MLX_MODEL=str(home), MAILCRAWL_ENGINE_MODEL='test-v1', MAILCRAWL_ENGINE_TOKEN=secrets.token_hex(32), MAILCRAWL_ENGINE_PORT=str(server.server_port))

    def cli(*args, reject=False):
        result = subprocess.run([binary, '--json', '--config', config, '--home', root / 'db',
                                 *args, '--account', 'personal'], cwd=root, env=env,
                                capture_output=True, timeout=30)
        doc = json.loads(result.stdout)
        assert (result.returncode > 0) == reject and doc['ok'] != reject, doc
        return doc

    cli('init', '--email', 'owner@example.com')
    config.write_text(config.read_text()+'\n[inference]\nembeddings=true\nsearch-embedding=true\nembedder="mlx"\n')
    (home / 'phase').write_text('batch')
    sync = ('sync', '--executor', adapter, '--executor-account', 'example-fixture',
            '--executor-namespace', 'tools.example_mail')
    assert cli(*sync, '--since', '100', '--until', '300')['n_new'] == 4
    assert cli('search', 'lantern')['hits']
    assert not server.calls
    if len(sys.argv) > 2:
        marker = Path(sys.argv[2])
        assert not marker.exists()
        cli('embed', '--embedder', 'mlx', reject=True)
        assert marker.exists(), "positive control did not enter the helper"
        marker.unlink()
    api = ('--embedder', 'api')
    assert cli('knn')['ok']
    assert not server.calls
    for mode in ('short', 'wrong', 'zero', 'offline', 'redirect'):
        server.mode = mode
        cli('embed', *api, reject=True)
    assert len(server.calls) == 5
    server.mode = 'ok'
    assert cli('embed', *api)['embedded'] == 1
    assert len(server.calls) == 7
    assert cli('embed', *api)['embedded'] == 0
    assert cli('search', 'lantern', *api)['hits']
    assert cli('search', 'lantern')['hits']
    assert cli(*sync, '--until', '301')['n_new'] == 0
    assert len(server.calls) == 7
    assert cli('search', 'unrelated', '--semantic', *api)['hits']
    env['MAILCRAWL_ENGINE_PORT'] = '1025' if server.server_port != 1025 else '1026'
    assert 'mismatch' in cli('search', 'unrelated', '--semantic', *api, reject=True)['detail']
    env['MAILCRAWL_ENGINE_PORT'] = str(server.server_port)
    env['MAILCRAWL_ENGINE_MODEL'] = 'test-v2'
    cli('search', 'unrelated', '--semantic', *api, reject=True)
    assert len(server.calls) == 8
    if len(sys.argv) > 2:
        assert not marker.exists()
        print('PASS zero inference helper launches and positive explicit MLX control')
    print('PASS 4 synthetic messages, idle replay, lexical search, 5 rejected responses, '
          'index, semantic query, model mismatch and API call counts')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Assertions required')
    with tempfile.TemporaryDirectory(prefix="mailcrawl-p10.", dir="/private/tmp") as temp, HTTPServer(('127.0.0.1', 0), Engine) as server:
        server.calls = []
        server.mode = 'ok'
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            verify(Path(sys.argv[1]).resolve(strict=True), Path(temp), server)
        finally:
            server.shutdown()
            thread.join()

# SPDX-License-Identifier: MIT
"""Verify synthetic sync and search through the real local embedding engine."""
import fcntl
import os
import secrets
import json
import http.client
import math
import struct
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def stop(server):
    if server.poll() is None:
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=10)


def parity(binary, env, root, port):
    text = 'task: search result | query: jardim de orquídeas'
    model = env['MAILCRAWL_ENGINE_MODEL']

    def post(name, value, status, extra=None, token=True):
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=15)
        try:
            headers = {'Content-Type': 'application/json', **(extra or {})}
            if token:
                headers['Authorization'] = 'Bearer ' + env['MAILCRAWL_ENGINE_TOKEN']
            body = json.dumps(dict(model=name, input=value), ensure_ascii=False).encode()
            conn.request('POST', '/v1/embeddings', body, headers)
            reply = conn.getresponse()
            raw = reply.read(65537)
            assert reply.status == status and len(raw) <= 65536, (reply.status, status)
            return json.loads(raw)
        finally:
            conn.close()

    post('wrong', text, 401, token=False)
    post('wrong', text, 401, {'Authorization': 'Bearer incorrect'}, token=False)
    post('wrong', text, 400)
    post(model, ' ', 400)
    post(model, 'x' * 32769, 400)
    post(model, text, 403, {'Origin': 'https://example.com'})
    post(model, text, 403, {'Host': 'example.com'})
    post(model, [text, ''], 400)
    post(model, [text] * 33, 400)
    payload = text.encode()
    result = subprocess.run([binary, '--blood-inference-child'], cwd=root,
                            env=dict(env, MAILCRAWL_MLX_MODE='mlx8', MAILCRAWL_MLX_MAX_TOKENS='2048'),
                            input=struct.pack('>BI', 0, len(payload)) + payload,
                            capture_output=True, timeout=30, check=True)
    assert result.stdout[:5] == struct.pack('>BI', 0, 6144)
    native = struct.unpack('<768d', result.stdout[5:])
    start = time.monotonic()
    doc = post(model, text, 200)
    elapsed = time.monotonic() - start
    assert doc['model'] == model and len(doc['data']) == 1 and doc['data'][0]['index'] == 0
    api = doc['data'][0]['embedding']
    assert len(api) == 768 and math.isclose(math.hypot(*api), 1, abs_tol=1e-4)
    error = max(abs(a - b) for a, b in zip(api, native))
    assert error < 1e-5, error
    pair = post(model, [text, 'task: classification | sports'], 200)['data']
    assert [row['index'] for row in pair] == [0, 1]
    assert len(pair[1]['embedding']) == 768 and pair[1]['embedding'] != pair[0]['embedding']
    assert max(abs(a - b) for a, b in zip(api, pair[0]['embedding'], strict=True)) < 1e-5
    print(f'PASS ordered pair, 9 invalid requests rejected, 768 dimensions, max absolute error {error:.8g}, HTTP {elapsed:.3f}s')


def verify(binary, model, root):
    home = root / 'home'
    home.mkdir()
    config = root / 'settings.toml'
    adapter = root / 'executor'
    adapter.write_text('#!' + str(Path(sys.executable).resolve()) + ' -I\n' +
                       Path(__file__).with_name('verify-mcr-gmail.py').read_text())
    adapter.chmod(0o700)
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    env = dict(PATH='/usr/bin:/bin', HOME=str(home), TMPDIR=str(home), HF_HUB_OFFLINE='1',
               MAILCRAWL_MLX_MODEL=str(model), MAILCRAWL_ENGINE_MODEL='mailcrawl-eg2-mlx8-v1',
               MAILCRAWL_ENGINE_PORT=str(port), MAILCRAWL_ENGINE_TOKEN=secrets.token_hex(32))
    no_token = {key: value for key, value in env.items() if key != 'MAILCRAWL_ENGINE_TOKEN'}
    missing = subprocess.run([binary, 'serve-embeddings'], cwd=root, env=no_token,
                             capture_output=True, timeout=10)
    assert missing.returncode != 0, 'server accepted missing token'

    def cli(*args, reject=False, missing_token=False, wrong_token=False):
        scoped = env if 'api' in args and not missing_token else no_token
        if wrong_token:
            scoped = dict(env, MAILCRAWL_ENGINE_TOKEN=secrets.token_hex(32))
        result = subprocess.run([binary, '--json', '--config', config, '--home', root / 'db',
                                 *args, '--account', 'personal'], cwd=root,
                                env=scoped,
                                capture_output=True, timeout=180)
        assert env['MAILCRAWL_ENGINE_TOKEN'].encode() not in result.stdout + result.stderr
        try:
            doc = json.loads(result.stdout)
        except (ValueError, UnicodeDecodeError) as error:
            raise AssertionError((args, result.returncode, result.stdout, result.stderr)) from error
        assert (result.returncode > 0) == reject and doc['ok'] != reject, (args, doc, result.stderr)
        return doc

    with (root / 'server.log').open('w+') as log:
        server = subprocess.Popen([binary, 'serve-embeddings'], cwd=root, env=env,
                                  stdout=log, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 10
            while True:
                if server.poll() is not None:
                    log.seek(0)
                    raise AssertionError(f'engine exited {server.returncode}: {log.read()}')
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=1):
                        break
                except OSError:
                    if time.monotonic() >= deadline:
                        log.seek(0)
                        raise AssertionError(f'engine did not become ready: {log.read()}')
                    time.sleep(0.1)

            parity(binary, env, root, port)
            cli('init', '--email', 'owner@example.com')
            config.write_text(config.read_text() + '\n[inference]\nembeddings=true\nsearch-embedding=true\nembedder="mlx"\n')
            (home / 'phase').write_text('batch')
            sync = ('sync', '--executor', adapter, '--executor-account', 'example-fixture',
                    '--executor-namespace', 'tools.example_mail')
            api = ('--embedder', 'api')
            assert cli(*sync, '--since', '100', '--until', '300')['n_new'] == 4
            lock = os.open('/private/tmp/com.theangrypit.mailcrawl.mlx.lock', os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                assert cli('embed', *api, reject=True)['error'] == 'inference_busy'
                assert cli('search', 'lantern')['hits']
            finally:
                os.close(lock)
            print('PASS busy lease, lexical search and explicit retry')
            assert 'MAILCRAWL_ENGINE_TOKEN' in cli('embed', *api, reject=True, missing_token=True)['detail']
            assert cli('embed', *api, reject=True, wrong_token=True)['error'] == 'engine_unauthorized'
            print('PASS missing and incorrect credentials refused')
            start = time.monotonic()
            assert cli('embed', *api)['embedded'] == 1
            print(f'index {time.monotonic() - start:.3f}s')
            assert cli('embed', *api)['embedded'] == 0
            assert cli(*sync, '--until', '301')['n_new'] == 0
            assert cli('search', 'lantern')['hits']
            assert cli('search', 'unrelated', '--semantic', *api)['hits']

            stop(server)
            assert cli('search', 'lantern')['hits']
            assert cli(*sync, '--until', '302')['n_new'] == 0
            failure = cli('search', 'unrelated', '--semantic', *api, reject=True)
            assert 'unavailable' in failure['detail'], failure
            print('PASS synthetic sync, API indexing and replay, lexical and semantic search, '
                  'and offline lexical search, sync and semantic failure')
        finally:
            stop(server)


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Assertions required')
    if len(sys.argv) != 3:
        raise SystemExit('usage: verify-native-api.py BINARY MODEL_DIR')
    binary = Path(sys.argv[1]).resolve(strict=True)
    model = Path(sys.argv[2]).resolve(strict=True)
    if not model.is_dir():
        raise SystemExit('MODEL_DIR must be a directory')
    with tempfile.TemporaryDirectory() as temp:
        verify(binary, model, Path(temp))

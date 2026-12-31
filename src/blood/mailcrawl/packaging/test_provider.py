import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

SETUP = Path(__file__).resolve().with_name('setup-embeddings.py')


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.calls.append('unexpected discovery')
        self.send_error(404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.server.calls.append((self.path, self.headers.get('Authorization'), body))
        vector = [1.0] * (4097 if body['model'] == 'short' else 768)
        data = json.dumps(dict(model=body['model'], data=[dict(index=0, embedding=vector)])).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class AgentCommands(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.env = dict(HOME=home.name, PATH='/usr/bin:/bin')
        self.profile = Path(home.name) / 'Library/Application Support/MailCrawl/eg2-v1/provider.json'
        self.server = HTTPServer(('127.0.0.1', 0), Fixture)
        self.server.calls = []
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, '-I', '-B', SETUP, *args], env=self.env,
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=10)
        self.assertEqual(result.returncode == 0, ok, result.stderr)
        return json.loads(result.stdout) if ok else result.stderr

    def connect(self, model, ok=True):
        return self.cli('connect', '--port', str(self.server.server_port), '--model', model, ok=ok)

    def test_no_catalog_and_preserved_selection(self):
        self.assertIsNone(self.cli('status')['selected'])
        self.assertFalse(self.profile.exists())
        self.assertFalse(self.connect('org/custom:v1')['indexed'])
        self.assertEqual(self.server.calls, [('/v1/embeddings', None,
                         dict(model='org/custom:v1', input='Synthetic blue bicycle'))])
        self.connect('short', ok=False)
        self.assertEqual(self.cli('status')['selected']['model'], 'org/custom:v1')
        self.assertEqual(self.profile.stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(self.server.calls), 2)

    def test_reject_invalid_input_without_probing(self):
        self.connect('x\nother', ok=False)
        self.cli('connect', '--port', '0', '--model', 'v1', ok=False)
        self.cli('index', ok=False)
        self.assertFalse(self.profile.exists())
        self.assertEqual(self.server.calls, [])

    def test_native_token_is_not_stored_or_forwarded_to_generic_services(self):
        self.connect('mailcrawl-eg2-mlx8-v1', ok=False)
        self.env['MAILCRAWL_ENGINE_TOKEN'] = 'a' * 64
        self.connect('mailcrawl-eg2-mlx8-v1')
        self.assertNotIn('a' * 64, self.profile.read_text())
        self.connect('generic')
        self.assertEqual([row[1] for row in self.server.calls], ['Bearer ' + 'a'*64, None])

    def test_install_delegates_and_only_persists_success(self):
        import contextlib
        import io
        import runpy
        from unittest.mock import patch
        main = runpy.run_path(str(SETUP.with_name('provider.py')))['main']
        self.connect('keep-v1')
        previous = self.profile.read_bytes()

        def success(argv, profile):
            self.assertEqual(argv, ['--install'])
            profile.update(python='/example/bin/python', model='/example/model')
            return 0

        with patch.object(sys, 'argv', ['setup', 'install']), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(self.profile.parent, lambda *_: 2), 2)
            self.assertEqual(self.profile.read_bytes(), previous)
            self.assertEqual(main(self.profile.parent, success), 0)
            self.assertEqual(json.loads(out.getvalue()), {'selected': {'provider': 'mlx-vlm'}, 'indexed': False})
        self.assertEqual(self.cli('status')['selected'], {'provider': 'mlx-vlm'})

    def test_agent_help_dry_run_and_missing_arguments(self):
        for command in ('status', 'connect', 'install', 'index', 'search'):
            output = subprocess.check_output([sys.executable, '-I', '-B', SETUP, command, '--help'],
                                             env=self.env, stdin=subprocess.DEVNULL, timeout=5)
            self.assertIn(b'Examples:', output)
        self.assertIn(b'Examples:', self.cli('connect', ok=False))
        for args in [('install',), ('connect', '--port', str(self.server.server_port), '--model', 'v1')]:
            self.assertTrue(self.cli(*args, '--dry-run')['dry_run'])
        self.assertFalse(self.profile.exists())
        self.assertFalse(self.server.calls)

    def test_legacy_profile_defaults_to_768(self):
        self.profile.parent.mkdir(mode=0o700, parents=True)
        self.profile.write_text(json.dumps(dict(provider='api', port=12000, model='v1')))
        self.profile.chmod(0o600)
        self.assertEqual(self.cli('status')['selected']['dimensions'], 768)
        self.assertFalse(self.server.calls)

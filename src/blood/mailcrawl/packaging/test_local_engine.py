import argparse
import io
import json
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

engine = runpy.run_path(str(Path(__file__).with_name('local-engine.py')))
choose = engine['choose']
model = 'synthetic-embed-v1'
candidate = '11434/' + model


class Discovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'private'
        self.calls = []
        self.vector = [1.0] * 768
        self.args = argparse.Namespace(discover=False, use_local=None)
        for ctx in (patch.dict(os.environ, {}, clear=True),
                    patch.dict(choose.__globals__, request=self.request),
                    patch('sys.stderr', io.StringIO()), patch('sys.stdout', io.StringIO())):
            ctx.start()
            self.addCleanup(ctx.stop)

    def request(self, port, payload=None):
        self.calls.append((port, payload))
        if port == 1234:
            raise ConnectionRefusedError()
        if payload is None:
            return {'data': [{'id': name} for name in
                             (model, model, 'chat', 'embed-cloud', 'embed;bad', 'embed\ncmd')]}
        return {'model': model, 'data': [{'index': 0, 'embedding': self.vector}]}

    def test_agent_inventory_is_read_only(self):
        self.args.discover = True
        with patch('sys.stdout', io.StringIO()) as out:
            choose(self.args, self.root)
            data = json.loads(out.getvalue())
        self.assertEqual(data['candidates'], [candidate])
        self.assertEqual(data['unavailable_ports'], [1234])
        self.assertFalse(data['verified'])
        self.assertEqual(self.calls, [(11434, None), (1234, None)])
        self.assertFalse(self.root.exists())

    def test_decline(self):
        with patch('sys.stdin', io.StringIO('\n')):
            self.assertEqual(choose(self.args, self.root), 2)
        self.assertFalse(self.root.exists())
        self.assertEqual(len(self.calls), 2)

    def test_interactive_choice(self):
        with patch('sys.stdin', io.StringIO('1\n')):
            self.assertEqual(choose(self.args, self.root), 0)
        self.assertIn(model, (self.root / 'activate-api.sh').read_text())
        self.assertEqual(self.calls[-1], (11434, {'model': model, 'input': 'Synthetic blue bicycle'}))

    def test_no_silent_fallback_or_write(self):
        self.args.use_local = candidate
        for self.vector in ([0]*768, [1]*4097, [float('nan')]*768, [True]*768):
            with self.assertRaises(ValueError):
                choose(self.args, self.root)
        self.args.use_local = '11434/unlisted'
        with self.assertRaises(ValueError):
            choose(self.args, self.root)
        self.assertFalse(self.root.exists())

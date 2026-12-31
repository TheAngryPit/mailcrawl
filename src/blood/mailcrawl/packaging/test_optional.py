import argparse
import io
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
setup = runpy.run_path(str(HERE / 'setup-embeddings.py'))
fetch = runpy.run_path(str(HERE / 'fetch-mlx-vlm.py'))


class OptionalTests(unittest.TestCase):
    def test_no_prompt_or_download_by_default(self):
        args = argparse.Namespace(install=False, check=False)
        with patch('sys.stdin', io.StringIO('yes\n')), patch('sys.stderr', io.StringIO()):
            self.assertFalse(setup['consent'](True, True, args))
            self.assertIn('No download', sys.stderr.getvalue())
            self.assertEqual(sys.stdin.tell(), 0)

    def test_prompt_is_opt_in(self):
        args = argparse.Namespace(install=False, check=False)
        for answer, expected in [('', False), ('\n', False), ('n', False), ('yes', True)]:
            with patch('sys.stdin', io.StringIO(answer)), patch('sys.stderr', io.StringIO()):
                sys.stdin.isatty = sys.stderr.isatty = lambda: True
                self.assertEqual(setup['consent'](False, True, args), expected)
                self.assertNotIn('PyPI', sys.stderr.getvalue())
                self.assertIn('1.18 GiB', sys.stderr.getvalue())

    def test_pins_and_invalid_download(self):
        self.assertEqual(len(fetch['locked_wheels']()), 63)
        self.assertEqual(len(fetch['PIN']), 7)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'new'
            with patch.object(sys, 'argv', ['fetch', '--install', str(dest), '--model-only']), \
                 patch.dict(fetch['main'].__globals__, urlopen=lambda *a, **k: io.BytesIO(b'invalid')), \
                 patch('signal.signal'), self.assertRaisesRegex(ValueError, 'SHA-256'):
                fetch['main']()
            self.assertFalse(dest.exists())

    def test_extra_payload_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'native.tar.gz'
            with tarfile.open(archive, 'w:gz') as tg:
                tg.addfile(tarfile.TarInfo('bin/mlx-vlm/hidden.whl'))
            result = subprocess.run([sys.executable, HERE / 'generate-homebrew.py', archive,
                                     '0.12.0', Path(tmp) / 'mailcrawl.rb'], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'unexpected native package member', result.stderr)


if __name__ == '__main__':
    unittest.main()

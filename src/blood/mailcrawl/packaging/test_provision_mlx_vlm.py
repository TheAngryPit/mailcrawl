import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).with_name('provision-mlx-vlm.py')
spec = importlib.util.spec_from_file_location('provision', SCRIPT)
provision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(provision)


class ProvisionTest(unittest.TestCase):
    def test_platform_tags(self):
        self.assertTrue(provision.compatible('test-1-cp312-cp312-macosx_15_0_arm64.whl'))
        self.assertTrue(provision.compatible('test-1-py3-none-any.whl'))
        self.assertTrue(provision.compatible('test-1-cp312-cp312-macosx_10_9_universal2.whl'))
        self.assertFalse(provision.compatible('test-1-cp312-cp312-macosx_16_0_arm64.whl'))
        self.assertFalse(provision.compatible('test-1-cp312-cp312-macosx_15_0_x86_64.whl'))
        self.assertFalse(provision.compatible('test-1.tar.gz'))

    def test_existing_destination_is_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            env = root / 'env'
            env.mkdir()
            marker = env / 'keep'
            marker.write_text('untouched')
            result = subprocess.run([sys.executable, str(SCRIPT), '--python', sys.executable,
                '--wheelhouse', str(root), '--destination', str(env)], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(marker.read_text(), 'untouched')

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS only')
    def test_failure_removes_new_environment(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            env = root / 'env'
            result = subprocess.run([sys.executable, str(SCRIPT), '--python', os.environ.get('TEST_PYTHON_312', sys.executable),
                '--wheelhouse', str(root), '--destination', str(env)], capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(env.exists())


if __name__ == '__main__':
    unittest.main()

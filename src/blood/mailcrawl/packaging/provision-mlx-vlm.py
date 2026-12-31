#!/usr/bin/env python3
"""Provision the optional MLX-VLM environment from a local wheelhouse."""
import argparse
import os
from pathlib import Path
import platform
import re
import signal
import shutil
import subprocess
import sys
import tempfile

PINS = Path(__file__).with_name('requirements-mlx-vlm.lock')
VERSIONS = '''
import importlib.metadata as metadata
import sys
assert sys.version_info[:2] == (3, 12)
for line in open(sys.argv[1]):
    line = line.strip()
    if line and not line.startswith('#'):
        name, version = line.split()[0].split('==')
        assert metadata.version(name) == version, (name, metadata.version(name), version)
'''
VERIFY = VERSIONS + '''
import mlx.core
from mlx_vlm.embedding_loader import load_embedding_model
from mlx_vlm.models.embedding_gemma2.image_processing_embedding_gemma2 import EmbeddingGemma2ImageProcessor
from transformers import AutoTokenizer
from transformers.models.gemma4.feature_extraction_gemma4 import Gemma4AudioFeatureExtractor
import numpy
print('Pinned versions and worker imports verified')
'''


def compatible(name):
    if not name.endswith('.whl'):
        return False
    parts = name[:-4].rsplit('-', 3)
    if len(parts) != 4:
        return False
    for tag in parts[-1].split('.'):
        if tag == 'any':
            return True
        match = re.fullmatch(r'macosx_(\d+)_(\d+)_(arm64|universal2)', tag)
        if match and (int(match[1]), int(match[2])) <= (15, 0):
            return True
    return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python', type=Path, required=True, help='absolute path to trusted arm64 CPython 3.12')
    parser.add_argument('--wheelhouse', type=Path, required=True, help='absolute path to trusted local wheels')
    parser.add_argument('--destination', type=Path, required=True, help='new absolute environment path')
    args = parser.parse_args()
    if not all(p.is_absolute() for p in (args.python, args.wheelhouse, args.destination)):
        parser.error('all paths must be absolute')
    if platform.system() != 'Darwin' or platform.machine() != 'arm64':
        parser.error('requires macOS on Apple silicon')
    if not args.python.is_file() or not args.wheelhouse.is_dir() or not args.destination.parent.is_dir():
        parser.error('Python, wheelhouse, and destination parent must exist')
    uv = shutil.which('uv')
    if not uv:
        parser.error('uv is required')
    try:
        args.destination.mkdir(mode=0o700)
    except FileExistsError:
        parser.error('destination already exists')
    def interrupted(signum, _frame):
        raise InterruptedError(f'interrupted by signal {signum}')
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupted)
    try:
        with tempfile.TemporaryDirectory(prefix='mailcrawl-vlm-') as temp:
            root = Path(temp)
            wheels = root / 'wheels'
            wheels.mkdir()
            for wheel in args.wheelhouse.iterdir():
                if wheel.is_file() and compatible(wheel.name):
                    (wheels / wheel.name).symlink_to(wheel.resolve())
            env = {'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'HOME': temp,
                   'TMPDIR': temp, 'HF_HUB_OFFLINE': '1', 'TRANSFORMERS_OFFLINE': '1',
                   'HF_HUB_DISABLE_TELEMETRY': '1', 'TOKENIZERS_PARALLELISM': 'false'}
            def run(*command):
                subprocess.run(command, env=env, check=True)
            run(str(args.python), '-I', '-c', 'import platform,sys; assert sys.version_info[:2] == (3,12) and platform.machine() == "arm64"')
            run(uv, 'venv', '--offline', '--no-config', '--no-python-downloads', '--python', str(args.python), str(args.destination))
            python = str(args.destination / 'bin' / 'python')
            run(uv, 'pip', 'install', '--offline', '--no-config', '--no-cache', '--no-index', '--find-links', str(wheels), '--only-binary', ':all:', '--no-deps', '--require-hashes', '--python', python, '-r', str(PINS))
            run(python, '-I', '-c', VERIFY, str(PINS))
    except BaseException:
        shutil.rmtree(args.destination)
        raise
    print(f'MAILCRAWL_VLM_PYTHON={args.destination / "bin" / "python"}')
    print('External pinned model required: set MAILCRAWL_VLM_MODEL to its absolute path.')
    print('Media decoding also needs a trusted external ffmpeg; see MAILCRAWL_VLM_FFMPEG.')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f'Provisioning failed: {exc}', file=sys.stderr)
        sys.exit(1)

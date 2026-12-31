#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Optional MLX-VLM setup. Only this command prompts for downloads."""
import argparse
import http.client
import hashlib
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
FETCH = HERE / 'fetch-mlx-vlm.py'
PROVISION = HERE / 'provision-mlx-vlm.py'
LOCK = HERE / 'requirements-mlx-vlm.lock'


def verify_model(root):
    pins = runpy.run_path(str(FETCH))['PIN']
    if not root.is_absolute() or not root.is_dir() or {p.name for p in root.iterdir()} != pins.keys():
        raise ValueError('Expected the exact pinned EG2 files in an absolute directory')
    for name, digest in pins.items():
        file = root / name
        if file.is_symlink() or not file.is_file():
            raise ValueError('Expected regular EG2 files')
        with file.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                raise ValueError('EG2 digest mismatch for ' + name)


def compatible(python):
    if not python.is_absolute() or not python.is_file():
        return False
    check = runpy.run_path(str(PROVISION))['VERSIONS']
    with tempfile.TemporaryDirectory() as home:
        return subprocess.run([python, '-I', '-B', '-c', check, LOCK],
                              env=dict(HOME=home, TMPDIR=home, PATH='/usr/bin:/bin'),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=15).returncode == 0


def consent(need_env, need_model, args):
    parts = []
    if need_env:
        parts.append('MLX-VLM from PyPI (162 MiB download, about 623 MiB installed)')
    if need_model:
        parts.append('EmbeddingGemma 2 from Hugging Face (1.18 GiB)')
    if not parts:
        return True
    print('Missing: ' + ' and '.join(parts), file=sys.stderr)
    if args.check:
        return False
    if args.install:
        return True
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        print('No download. Use --install to opt in.', file=sys.stderr)
        return False
    print('Download and install locally? [y/N] ', end='', file=sys.stderr, flush=True)
    return sys.stdin.readline().strip().lower() in ('y', 'yes')


def main(argv=None, installed=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true', help='offline check only')
    mode.add_argument('--install', action='store_true', help='approve missing downloads')
    mode.add_argument('--discover', action='store_true', help='JSON local model inventory only, no inference')
    mode.add_argument('--use-local', metavar='PORT/MODEL', help='approve synthetic test of a trusted text service')
    parser.epilog = 'Agent commands: status, install, connect, index, search. Examples: mailcrawl-embeddings status | mailcrawl-embeddings connect --port 11434 --model custom-v1'
    if argv is None and sys.argv[1:2] and sys.argv[1] in ('status', 'install', 'connect', 'index', 'search'):
        os.umask(0o077)
        return runpy.run_path(str(HERE / 'provider.py'))['main'](
            Path.home() / 'Library/Application Support/MailCrawl/eg2-v1', main)
    args = parser.parse_args(argv)
    os.umask(0o077)
    root = Path.home() / 'Library/Application Support/MailCrawl/eg2-v1'
    if args.discover or args.use_local or (
            not args.check and not args.install and sys.stdin.isatty() and sys.stderr.isatty()):
        decision = runpy.run_path(str(HERE / 'local-engine.py'))['choose'](args, root)
        if decision is not None:
            return decision
    if sys.version_info[:2] != (3, 12) or not __debug__ or os.uname().machine != 'arm64' or sys.platform != 'darwin':
        parser.error('Use trusted macOS arm64 CPython 3.12 without optimization')
    if os.getenv('MAILCRAWL_VLM_PACKAGES'):
        parser.error('Unset MAILCRAWL_VLM_PACKAGES first')
    env = root / 'env'
    configured = os.getenv('MAILCRAWL_VLM_PYTHON')
    python = Path(configured) if configured else env / 'bin/python' if env.exists() else Path(sys.executable)
    need_env = not compatible(python)
    if need_env and (configured or env.exists()):
        parser.error('Configured or managed Python failed the pinned version check. Left unchanged.')
    model = Path(os.getenv('MAILCRAWL_VLM_MODEL') or root / 'model')
    need_model = not model.exists()
    if not need_model or os.getenv('MAILCRAWL_VLM_MODEL'):
        verify_model(model)
    if not consent(need_env, need_model, args):
        return 2
    if args.check:
        print('Pinned versions and EG2 files found. No inference performed.')
        return 0
    if need_env and not shutil.which('uv'):
        parser.error('Install uv before provisioning the optional environment')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        parser.error('Expected a private user-owned directory')
    if need_env or need_model:
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            dest = Path(tmp) / 'download'
            flags = [] if need_env and need_model else ['--wheels-only' if need_env else '--model-only']
            subprocess.run([sys.executable, '-I', '-B', FETCH, '--install', dest, *flags], check=True)
            if need_model:
                verify_model(dest / 'model')
            if need_env:
                subprocess.run([sys.executable, '-I', '-B', PROVISION, '--python', sys.executable,
                                '--wheelhouse', dest / 'wheels', '--destination', env], check=True)
                python = env / 'bin/python'
            if need_model:
                model.mkdir(mode=0o700)
                (dest / 'model').replace(model)
    scratch = root / 'scratch'
    scratch.mkdir(mode=0o700, exist_ok=True)
    if scratch.is_symlink() or scratch.stat().st_uid != os.getuid() or scratch.stat().st_mode & 0o077:
        parser.error('Unsafe scratch directory')
    with tempfile.NamedTemporaryFile('w', dir=root, delete=False) as f:
        f.write('unset MAILCRAWL_VLM_PACKAGES\n')
        for key, value in dict(PYTHON=python, MODEL=model, SCRATCH=scratch).items():
            f.write('export MAILCRAWL_VLM_' + key + '=' + shlex.quote(str(value)) + '\n')
    Path(f.name).replace(root / 'activate.sh')
    if installed is not None:
        installed.update(python=str(python), model=str(model))
        return 0
    print('To enable in this shell, run: . ' + shlex.quote(str(root / 'activate.sh')))
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError, OverflowError, RecursionError, http.client.HTTPException, subprocess.SubprocessError) as error:
        sys.exit(str(error))

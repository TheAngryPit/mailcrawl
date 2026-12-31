#!/usr/bin/env python3
"""Download the optional pinned MLX-VLM model and wheels from upstream."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import signal
import sys
from urllib.parse import quote, urlparse
from urllib.request import urlopen

MODEL_BASE = ('https://huggingface.co/mlx-community/embeddinggemma-2-8bit/resolve/'
              '7505ef2f8ddef45efef6d060865f27989b3c9cec')
PIN = {
    'config.json': '35e55812554bf172f9321f5c6a25d58810432db9eeeb38094723a04e8d3dd9af',
    'model.safetensors': '6b7e97f9687ad422ab3625a1cdf6002892187d7dd04d01b2a09253fa1e5d4cfd',
    'model.safetensors.index.json': 'f7244e4a2294cec8281fd884ab93e0a1df53a24bd4de8ac9e5882743bd1c502c',
    'preprocessor_config.json': 'ea2ae257e901064abdd98dceb19f2b0da06af600bed15e0f99f5c85c37ee9d78',
    'processor_config.json': '168f6a08522f3ce5dea596d94d003af2fd691742d4f41fe1f9d8cce76bfbf69c',
    'tokenizer.json': '4d777ef5bdc1aa36227abdfb77c3e49e7b9c892d16e1b6bda41c393504828be4',
    'tokenizer_config.json': '17bd5d6e9364ca49a534e1502076593317c298d4a663623091ed45388f004874',
}
LOCK = Path(__file__).with_name('requirements-mlx-vlm.lock')


def download(url, destination, expected):
    digest = hashlib.sha256()
    with urlopen(url, timeout=180) as response, destination.open('xb') as output:
        while chunk := response.read(1024 * 1024):
            digest.update(chunk)
            output.write(chunk)
    if digest.hexdigest() != expected:
        raise ValueError(f'SHA-256 mismatch: {destination.name}')


def locked_wheels():
    pattern = re.compile(r'([A-Za-z0-9_.-]+)==([A-Za-z0-9_.+-]+) --hash=sha256:([0-9a-f]{64})')
    entries = []
    for line in LOCK.read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        match = pattern.fullmatch(line)
        if not match:
            raise ValueError(f'Invalid lock entry: {line}')
        entries.append(match.groups())
    if not entries:
        raise ValueError('Empty wheel lock')
    return entries


def fetch_wheels(directory):
    for name, version, digest in locked_wheels():
        url = f'https://pypi.org/pypi/{quote(name, safe="")}/{quote(version, safe="")}/json'
        with urlopen(url, timeout=180) as response:
            metadata = json.load(response)
        matches = [item for item in metadata['urls']
                   if item.get('packagetype') == 'bdist_wheel'
                   and item.get('digests', {}).get('sha256') == digest]
        if len(matches) != 1:
            raise ValueError(f'Expected one locked wheel for {name}=={version}, found {len(matches)}')
        item = matches[0]
        filename = item['filename']
        parsed = urlparse(item['url'])
        if (Path(filename).name != filename or not filename.endswith('.whl')
                or parsed.scheme != 'https' or parsed.netloc != 'files.pythonhosted.org'
                or parsed.path.rsplit('/', 1)[-1] != filename):
            raise ValueError(f'Invalid upstream wheel URL for {name}')
        print(f'Downloading {filename}', flush=True)
        download(item['url'], directory / filename, digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', required=True, type=Path, metavar='DEST',
                        help='new destination directory')
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument('--model-only', action='store_true')
    choice.add_argument('--wheels-only', action='store_true')
    args = parser.parse_args()
    try:
        args.install.mkdir(mode=0o700)
    except FileExistsError:
        parser.error('destination already exists')

    def interrupted(signum, _frame):
        raise InterruptedError(f'interrupted by signal {signum}')

    try:
        for sig in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, interrupted)
        if not args.wheels_only:
            model = args.install / 'model'
            model.mkdir()
            for name, digest in PIN.items():
                print(f'Downloading {name}', flush=True)
                download(f'{MODEL_BASE}/{name}', model / name, digest)
        if not args.model_only:
            wheels = args.install / 'wheels'
            wheels.mkdir()
            fetch_wheels(wheels)
    except BaseException:
        shutil.rmtree(args.install)
        raise
    print(f'Downloaded verified files to {args.install}')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError) as error:
        print(f'fetch-mlx-vlm: {error}', file=sys.stderr)
        sys.exit(1)

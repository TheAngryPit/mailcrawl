# SPDX-License-Identifier: MIT
"""Agent commands for one explicit local provider per user."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def validate(port, model):
    if type(port) is not int or not 1024 < port <= 65535:
        raise ValueError('Expected a loopback port from 1025 to 65535')
    if not isinstance(model, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,127}', model):
        raise ValueError('Invalid model ID')


def save(root, profile):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise ValueError('Unsafe setup directory')
    with tempfile.NamedTemporaryFile('w', dir=root, delete=False) as f:
        json.dump(profile, f)
    Path(f.name).replace(root / 'provider.json')


def load(root):
    path = root / 'provider.json'
    if not path.exists():
        return None
    if root.is_symlink() or path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
        raise ValueError('Unsafe provider profile')
    for item in (root, path):
        if item.stat().st_uid != os.getuid() or item.stat().st_mode & 0o077:
            raise ValueError('Expected a private provider profile')
    profile = json.loads(path.read_text())
    if (isinstance(profile, dict) and set(profile) == {'provider', 'python', 'model'}
            and profile['provider'] == 'mlx-vlm'
            and all(isinstance(profile[k], str) and Path(profile[k]).is_absolute() for k in ('python', 'model'))):
        return profile
    if isinstance(profile, dict):
        profile.setdefault('dimensions', 768)
    if not isinstance(profile, dict) or set(profile) != {'provider', 'port', 'model', 'dimensions'} or profile['provider'] != 'api':
        raise ValueError('Invalid provider profile')
    validate(profile['port'], profile['model'])
    dim = profile['dimensions']
    if type(dim) is not int or not 1 <= dim <= 4096 or (profile['model'] == 'mailcrawl-eg2-mlx8-v1' and dim != 768):
        raise ValueError('Invalid provider dimensions')
    return profile


class CommandParser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(2, f'{self.prog}: {message}\n{self.epilog or "Try mailcrawl-embeddings --help"}\n')


def main(root, setup):
    parser = CommandParser(prog='mailcrawl-embeddings', description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    examples = {'status': 'status', 'install': 'install --dry-run',
                'connect': 'connect --port 11434 --model custom-v1',
                'index': 'index --account personal',
                'search': 'search "blue bicycle" --account personal'}
    for name, example in examples.items():
        command = actions.add_parser(name, epilog='Examples: mailcrawl-embeddings ' + example)
        if name in ('install', 'connect'):
            command.add_argument('--dry-run', action='store_true', help='No request or profile change')
        if name == 'connect':
            command.add_argument('--port', type=int, required=True)
            command.add_argument('--model', required=True)
        if name in ('index', 'search'):
            command.add_argument('args', nargs=argparse.REMAINDER, help='Native archive and account flags')
    args, rest = parser.parse_known_args()
    profile = load(root) if args.action in ('status', 'index', 'search') else None
    if args.action in ('index', 'search'):
        if not profile:
            raise ValueError('Choose install or connect before indexing or semantic search')
        flags = sys.argv[2:]
        if any(arg.split('=')[0] == '--embedder' for arg in flags):
            raise ValueError('Provider controlled by connect or install')
        if profile['provider'] == 'api':
            os.environ.update(MAILCRAWL_ENGINE_DIMENSIONS=str(profile['dimensions']), MAILCRAWL_ENGINE_PORT=str(profile['port']), MAILCRAWL_ENGINE_MODEL=profile['model'])
        else:
            os.environ.pop('MAILCRAWL_VLM_PACKAGES', None)
            os.environ['MAILCRAWL_VLM_PYTHON'] = profile['python']
            os.environ['MAILCRAWL_VLM_MODEL'] = profile['model']
            os.environ['MAILCRAWL_VLM_SCRATCH'] = str(root / 'scratch')
        binary = HERE.parent / 'bin/mailcrawl'
        if not binary.is_file():
            raise ValueError('Place the recipe next to bin/ from the native package')
        command = ['embed'] if args.action == 'index' else ['search', '--semantic']
        os.execv(binary, [str(binary), '--json', *command, '--embedder', profile['provider'], *flags])
    if rest:
        parser.error('Unexpected arguments')
    if args.action == 'status':
        selected = {'provider': 'mlx-vlm'} if profile and profile['provider'] == 'mlx-vlm' else profile
        print(json.dumps(dict(selected=selected, recommended='mlx-vlm', keyword_available=True,
                              contract=dict(host='127.0.0.1', path='/v1/embeddings', min_dimensions=1, max_dimensions=4096,
                                            scope='text', catalog_required=False),
                              managed_python=(root/'env/bin/python').is_file(),
                              managed_weights=(root/'model/model.safetensors').is_file(),
                              python312=sys.version_info[:2] == (3, 12), uv=bool(shutil.which('uv')),
                              full_download_mib=1370, approval_required=['install', 'connect', 'index'])))
        return 0
    if args.action == 'connect':
        validate(args.port, args.model)
    if args.dry_run:
        print(json.dumps(dict(action=args.action, dry_run=True, indexed=False, provider='api' if args.action == 'connect' else 'mlx-vlm')))
        return 0
    if args.action == 'connect':
        engine = runpy.run_path(str(HERE / 'local-engine.py'))
        dim = engine['probe'](args.port, args.model)
        profile = dict(provider='api', port=args.port, model=args.model, dimensions=dim)
    else:
        profile = dict(provider='mlx-vlm')
        with contextlib.redirect_stdout(sys.stderr):
            rc = setup(['--install'], profile)
        if rc:
            return rc
    save(root, profile)
    selected = {'provider': 'mlx-vlm'} if profile['provider'] == 'mlx-vlm' else profile
    print(json.dumps(dict(selected=selected, indexed=False)))
    return 0

# SPDX-License-Identifier: MIT
"""On-demand model discovery. Never send a query, message or credential."""
import http.client
import json
import math
import os
from pathlib import Path
import re
import shlex
import sys
import tempfile


def request(port, payload=None):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=0.5 if payload is None else 15)
    try:
        if payload is None:
            conn.request('GET', '/v1/models')
        else:
            headers = {'Content-Type': 'application/json'}
            if payload['model'] == 'mailcrawl-eg2-mlx8-v1':
                token = os.getenv('MAILCRAWL_ENGINE_TOKEN', '')
                if not re.fullmatch('[a-f0-9]{64}', token):
                    raise ValueError('Native engine requires MAILCRAWL_ENGINE_TOKEN')
                headers.update(Authorization='Bearer ' + token)
                headers['X-MailCrawl-Profile'] = ('original' if os.getenv('MAILCRAWL_MLX_OPTIMIZED') != '1'
                                                  else 'gpu-jit-v1' if os.getenv('MAILCRAWL_MLX_JIT') == '1'
                                                  else 'gpu-v1')
            conn.request('POST', '/v1/embeddings', json.dumps(payload), headers)
        response = conn.getresponse()
        raw = response.read(262145) if response.status == 200 else b''
        if not raw or len(raw) > 262144:
            raise ValueError('Invalid local response')
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError('Invalid local response')
        return result
    finally:
        conn.close()


def discover():
    found, unavailable = set(), []
    ports = [11434, 1234]
    port = os.getenv('MAILCRAWL_ENGINE_PORT', '')
    if re.fullmatch('[0-9]{4,5}', port) and 1024 < int(port) <= 65535:
        ports = [int(port)]
    for port in dict.fromkeys(ports):
        try:
            rows = request(port).get('data')
            if not isinstance(rows, list):
                raise ValueError('Invalid model list')
        except (OSError, http.client.HTTPException, ValueError, RecursionError):
            unavailable.append(port)
            continue
        for row in rows:
            name = row.get('id') if isinstance(row, dict) else None
            if (isinstance(name, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}', name)
                    and re.search('embed|bge-|e5-', name, re.I)
                    and not re.search('cloud|remote', name, re.I)):
                found.add(f'{port}/{name}')
    return sorted(found), unavailable


def probe(port, model):
    result = request(port, {'model': model, 'input': 'Synthetic blue bicycle'})
    rows = result.get('data')
    if (result.get('model') != model or not isinstance(rows, list) or len(rows) != 1
            or not isinstance(rows[0], dict) or type(rows[0].get('index')) is not int
            or rows[0]['index'] != 0):
        raise ValueError('Incompatible local embedding response')
    vec = rows[0].get('embedding')
    if (not isinstance(vec, list) or not 1 <= len(vec) <= 4096
            or (model == "mailcrawl-eg2-mlx8-v1" and len(vec) != 768)
            or not all(type(v) in (int, float) and math.isfinite(v) for v in vec)
            or not 0 < sum(v*v for v in vec) < math.inf):
        raise ValueError('Expected a finite nonzero vector of 1 to 4096 coordinates (native EG2 requires 768)')
    return len(vec)


def approve(candidate, root):
    port, model = candidate.split('/', 1)
    dim = probe(int(port), model)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or root.stat().st_uid != os.getuid() or root.stat().st_mode & 0o077:
        raise ValueError('Unsafe setup directory')
    with tempfile.NamedTemporaryFile('w', dir=root, delete=False) as out:
        out.write(f'export MAILCRAWL_ENGINE_DIMENSIONS={dim}\nexport MAILCRAWL_ENGINE_PORT={port}\nexport MAILCRAWL_ENGINE_MODEL={shlex.quote(model)}\n')
    target = root / 'activate-api.sh'
    Path(out.name).replace(target)
    print('Text only. Activate in this shell: . ' + shlex.quote(str(target)))
    print('Use --embedder api. No mail was indexed.')
    return 0


def choose(args, root):
    candidates, unavailable = discover()
    if args.discover:
        print(json.dumps(dict(candidates=candidates, unavailable_ports=unavailable,
                              verified=False, scope='text', requires_consent=True,
                              alternatives=['keyword', 'mlx-vlm'], full_download_mib=1370)))
        return 0
    if args.use_local:
        if args.use_local not in candidates:
            raise ValueError('Selected model is no longer advertised. Run --discover again.')
        return approve(args.use_local, root)
    if candidates:
        print('Search by meaning. Local text services found (not verified):', file=sys.stderr)
        for i, candidate in enumerate(candidates, 1):
            print(f'  {i}. 127.0.0.1:{candidate}', file=sys.stderr)
        print('Select a trusted service to test with synthetic text. It may load a model. '
              'When enabled it receives indexed text and queries and may forward them. '
              'M = MLX-VLM for media, Enter = keep keyword search. ', file=sys.stderr, end='', flush=True)
        answer = sys.stdin.readline().strip().lower()
        if answer == 'm':
            return None
        if answer in {str(i+1) for i in range(len(candidates))}:
            return approve(candidates[int(answer)-1], root)
        return 2
    print('No local text candidate confirmed. MLX-VLM adds search by meaning and media. '
          'Keyword search works without it.', file=sys.stderr)
    return None

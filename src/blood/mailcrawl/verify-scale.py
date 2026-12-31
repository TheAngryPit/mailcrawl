#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise one explicitly selected synthetic MBOX size in a disposable lab."""
import argparse
import base64
import hashlib
import json
import math
import os
import re
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

MIB = 1048576


def interrupted(signum, _frame):
    raise KeyboardInterrupt(f"received signal {signum}")


def run(binary, root, *args, expect_success=True):
    command = [str(binary), '--json', '--home', str(root / 'db'), '--config', str(root / 'settings.toml'), *args, '--account', 'personal']
    env = {'HOME': str(root / 'home'), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}
    start = time.monotonic()
    proc = subprocess.Popen(['/usr/bin/time', '-l', *command], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, start_new_session=True)
    try:
        stdout, stderr = proc.communicate()
    except BaseException:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
        raise
    elapsed = time.monotonic() - start
    try:
        result = json.loads(stdout)
    except (ValueError, UnicodeDecodeError):
        raise RuntimeError(f'{args[0]} returned non-JSON (exit {proc.returncode}): {stderr.decode(errors="replace")[:1000]}')
    if expect_success != (proc.returncode == 0 and result.get('ok') is True):
        raise RuntimeError(f'{args[0]} unexpected exit {proc.returncode}: {result}; {stderr.decode(errors="replace")[:1000]}')
    peak = re.search(rb'(\d+)\s+maximum resident set size', stderr)
    if not peak:
        raise RuntimeError('missing macOS peak RSS measurement')
    print(json.dumps({'peak_rss_bytes': int(peak[1]), 'step': ' '.join(args[:2]), 'seconds': round(elapsed, 3), 'exit': proc.returncode, 'result': result}), flush=True)
    return result


def message(number, attachment):
    headers = (f'From {number}@xxx Thu Jan 02 10:00:00 +0000 2020\n'
               f'X-GM-THRID: {number}\nX-Gmail-Labels: Caixa de entrada\n'
               f'From: Sender <sender@example.com>\nTo: Owner <owner@example.com>\n'
               f'Subject: Synthetic item {number}\nMessage-ID: <m{number}@example.com>\n'
               f'Date: Thu, 02 Jan 2020 10:00:00 +0000\nMIME-Version: 1.0\n').encode()
    if attachment is None:
        return headers + b'Content-Type: text/plain; charset=UTF-8\n\nSynthetic small message.\n\n'
    return (headers + b'Content-Type: multipart/mixed; boundary="scale-boundary"\n\n'
            b'--scale-boundary\nContent-Type: text/plain; charset=UTF-8\n\nSynthetic message with attachment.\n'
            b'--scale-boundary\nContent-Type: application/octet-stream\n'
            b'Content-Disposition: attachment; filename="synthetic.bin"\n'
            b'Content-Transfer-Encoding: base64\n\n' + attachment + b'\n--scale-boundary--\n\n')


def validate(result, seen, added, duplicate):
    for key, value in {'n_seen': seen, 'n_new': added, 'n_dup': duplicate, 'n_error': 0, 'n_refused': 0}.items():
        if result.get(key) != value:
            raise AssertionError(f'{key}: expected {value}, got {result.get(key)}')


def inspect_database(path, count, large, digest, prefix_bytes):
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True) as db:
        rows = db.execute('SELECT count(*) FROM messages').fetchone()[0]
        hashes = db.execute('SELECT file_sha256, count(*) FROM attachments GROUP BY file_sha256').fetchall()
        checkpoint = db.execute('SELECT bytes, records, digest FROM p4_checkpoint WHERE id=1').fetchone()
    if rows != count or hashes != [(digest, large)] or checkpoint[:2] != (prefix_bytes, count):
        raise AssertionError(f'database mismatch: rows={rows}, hashes={hashes}, checkpoint={checkpoint}')
    with (path.parent / 'attachments' / digest).open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != digest:
            raise AssertionError('stored attachment digest mismatch')
    return checkpoint[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', type=Path, help='native executable')
    size = parser.add_mutually_exclusive_group(required=True)
    size.add_argument('--size-gb', type=int, choices=(1, 10, 50), help='decimal GB, one size per run')
    size.add_argument('--dry-run', action='store_true', help='small synthetic harness check')
    parser.add_argument('--reference', type=Path, help='optional Python reference CLI executable; compare initial import counts')
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    reference = args.reference.resolve(strict=True) if args.reference else None
    for executable in (binary, reference):
        if executable and (not executable.is_file() or not os.access(executable, os.X_OK)):
            parser.error(f'not executable: {executable}')
    target = 2 * MIB if args.dry_run else args.size_gb * 1_000_000_000
    needed = target * (4 if reference else 3) + 256 * MIB
    free = shutil.disk_usage('/private/tmp').free
    if free < needed:
        raise RuntimeError(f'insufficient free space: need at least {needed} bytes, have {free}')
    os.umask(0o077)
    signal.signal(signal.SIGTERM, interrupted)
    with tempfile.TemporaryDirectory(prefix='mailcrawl-p10.', dir='/private/tmp') as temp:
        root = Path(temp)
        (root / 'home').mkdir()
        fixture = root / 'scale.mbox'
        payload = b'0123456789abcdef' * (128 * 1024)
        encoded = base64.encodebytes(payload)
        expected_hash = hashlib.sha256(payload).hexdigest()
        count = large = 0
        with fixture.open('wb') as f:
            while f.tell() < target:
                count += 1
                large_message = count % 3 != 0
                large += int(large_message)
                f.write(message(count + 1500, encoded if large_message else None))
        initial_bytes = fixture.stat().st_size
        budget = math.ceil((initial_bytes + MIB) / MIB)
        if budget > 65536:
            raise RuntimeError('fixture exceeds the native 65536 MiB budget cap')
        print(json.dumps({'fixture_bytes': initial_bytes, 'messages': count, 'attachments': large,
                          'attachment_sha256': expected_hash, 'budget_mib': budget, 'free_bytes_before': free}), flush=True)
        run(binary, root, 'init', '--email', 'owner@example.com')
        if initial_bytes > MIB:
            failure = run(binary, root, 'import', 'mbox', str(fixture), '--max-import-mib', '1', expect_success=False)
            if failure.get('detail') != 'mbox import byte limit exceeded':
                raise AssertionError(f'unexpected budget failure: {failure}')
        first = run(binary, root, 'import', 'mbox', str(fixture), '--max-import-mib', str(budget), '--export-attachments')
        validate(first, count, count, 0)
        db_path = Path(first['database'])
        with fixture.open('rb') as f:
            expected_prefix = hashlib.file_digest(f, 'sha256').hexdigest()
        if inspect_database(db_path, count, large, expected_hash, initial_bytes) != expected_prefix:
            raise AssertionError('checkpoint digest differs from fixture SHA-256')
        if run(binary, root, 'stats').get('messages') != count:
            raise AssertionError('stats message count mismatch')
        if reference:
            refroot = root / 'reference'
            refroot.mkdir()
            (refroot / 'home').mkdir()
            run(reference, refroot, 'init', '--email', 'owner@example.com')
            ref = run(reference, refroot, 'import', 'mbox', str(fixture), '--max-import-mib', str(budget))
            validate(ref, count, count, 0)
            with sqlite3.connect(f"file:{ref['database']}?mode=ro", uri=True) as db:
                ref_hashes = db.execute('SELECT file_sha256, count(*) FROM attachments GROUP BY file_sha256').fetchall()
            if ref_hashes != [(expected_hash, large)]:
                raise AssertionError(f'reference attachment hashes mismatch: {ref_hashes}')
        replay = run(binary, root, 'import', 'mbox', str(fixture), '--max-import-mib', str(budget), '--export-attachments')
        validate(replay, count, 0, count)
        with fixture.open('ab') as f:
            f.write(message(count + 1501, None))
        append = run(binary, root, 'import', 'mbox', str(fixture), '--max-import-mib', str(budget), '--export-attachments')
        validate(append, count + 1, 1, count)
        inspect_database(db_path, count + 1, large, expected_hash, fixture.stat().st_size)
        if run(binary, root, 'stats').get('messages') != count + 1:
            raise AssertionError('stats after append mismatch')
        print('PASS: synthetic import, replay, append, limits and attachment hashes', flush=True)
    print('Disposable lab removed', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        print(f'FAIL: {exc}', file=sys.stderr, flush=True)
        sys.exit(1)

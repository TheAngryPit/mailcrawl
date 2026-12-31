#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise a real Homebrew upgrade in an isolated prefix with synthetic mail."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


def command(args, env, *, ok=True, cwd=None, timeout=180):
    result = subprocess.run(list(map(str, args)), env=env, cwd=cwd,
                            capture_output=True, text=True, timeout=timeout)
    if (result.returncode == 0) != ok:
        raise AssertionError((str(args[0]), result.returncode, result.stdout[-800:], result.stderr[-800:]))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--recipe', type=Path)
    parser.add_argument('old', type=Path, help='previous native package archive')
    parser.add_argument('new', type=Path, help='candidate native package archive')
    parser.add_argument('--baseline', action='store_true',
                        help='expect the previously observed missing migration')
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit('Assertions must be enabled')
    old, new = args.old.resolve(strict=True), args.new.resolve(strict=True)
    brew_source = Path('/opt/homebrew').resolve(strict=True)
    generator = Path(__file__).with_name('generate-homebrew.py')
    os.umask(0o077)
    with tempfile.TemporaryDirectory(prefix='mailcrawl-brew57-', dir=Path.home() / '.cache') as temp:
        root = Path(temp)
        prefix, user, cache = (root / part for part in ('brew', 'home', 'cache'))
        user.mkdir()
        cache.mkdir()
        env = dict(os.environ, HOME=str(user), HOMEBREW_CACHE=str(cache),
                   HOMEBREW_NO_AUTO_UPDATE='1', HOMEBREW_NO_ANALYTICS='1',
                   HOMEBREW_NO_INSTALL_FROM_API='1', HOMEBREW_NO_INSTALL_CLEANUP='1',
                   HOMEBREW_NO_INSTALLED_DEPENDENTS_CHECK='1',
                   HOMEBREW_NO_ENV_HINTS='1', GIT_TERMINAL_PROMPT='0')
        command(['/usr/bin/git', 'clone', '--quiet', '--shared', brew_source, prefix], env)
        command(['/bin/cp', '-cR', brew_source / 'Library/Homebrew/vendor',
                 prefix / 'Library/Homebrew/vendor'], env)
        brew = prefix / 'bin/brew'
        repo = command([brew, '--repository'], env).stdout.strip()
        assert Path(repo).resolve() == prefix.resolve(), repo
        tap = prefix / 'Library/Taps/local/homebrew-lab'
        formula = tap / 'Formula/mailcrawl.rb'
        formula.parent.mkdir(parents=True)
        command(['/usr/bin/git', 'init', '--quiet', tap], env)
        core = prefix / 'Library/Taps/homebrew/homebrew-core'
        (core / 'Formula').mkdir(parents=True)
        command(['/usr/bin/git', 'init', '--quiet', core], env)
        command(['python3', '-B', generator, '--legacy-fixture', old, '0.11.0', formula], env)
        command([brew, 'install', '--formula', 'local/lab/mailcrawl'], env)
        executable = prefix / 'bin/mailcrawl'
        assert executable.exists()

        def fixture(name):
            profile = root / name / '.mailcrawl-native'
            profile.mkdir(parents=True)
            home = profile / 'home'
            home.mkdir()
            db = profile / 'archive/personal.db'
            config = profile / 'config.toml'
            menv = {'HOME': str(home), 'TMPDIR': str(home), 'PATH': '/usr/bin:/bin'}

            def invoke(*args, ok=True):
                result = command([executable, '--home', db.parent, '--config', config,
                                  '--json', *args, '--account', 'personal'], menv, ok=ok)
                return json.loads(result.stdout) if ok else result

            invoke('init', '--email', 'owner@example.com')
            mbox = profile / 'old.mbox'
            mbox.write_text('''From 1501@example.com Thu Jan 02 10:00:00 +0000 2020
X-GM-THRID: 1501
From: Sender <sender@example.com>
To: Owner <owner@example.com>
Subject: Orchid note
Message-ID: <orchid@example.com>
Date: Thu, 02 Jan 2020 10:00:00 +0000
Content-Type: text/plain; charset=UTF-8

Orchid body.

''')
            assert invoke('import', 'mbox', mbox)['n_new'] == 1
            assert len(invoke('search', 'Orchid')['hits']) == 1
            return profile, db, mbox, menv, invoke

        good = fixture('good')
        missing = fixture('missing')
        formula.unlink()
        recipe = ['--recipe', args.recipe.resolve(strict=True)] if args.recipe else []
        command(['python3', '-B', generator, *recipe, new, '0.12.0', formula], env)
        upgrade = command([brew, 'upgrade', 'local/lab/mailcrawl'], env)
        assert (prefix / 'Cellar/mailcrawl/0.11.0').is_dir()
        assert (prefix / 'Cellar/mailcrawl/0.12.0').is_dir()

        if recipe:
            assert 'Keyword search is ready' in upgrade.stdout + upgrade.stderr
            print('PASS Homebrew displayed the optional setup instructions')
            helper = prefix / 'bin/mailcrawl-embeddings'
            assert '--discover' in command([helper, '--help'], env).stdout
            print('PASS optional setup entry available without installing weights')
        helpers = prefix / 'Cellar/mailcrawl/0.12.0/libexec/bin/mlx-vlm'
        for name in ('worker.py', 'encoder.py', 'requirements-macos-arm64.txt'):
            assert (helpers / name).is_file() and not (helpers / name).is_symlink()
        if os.environ.get('MAILCRAWL_VLM_MODEL'):
            migration = generator.parent.parent / 'verify-vlm-migration.py'
            print(command(['python3', '-B', migration, executable], env, timeout=600).stdout)

        def mcr(f, action, *argv, ok=True):
            profile, db, _, menv, _ = f
            result = command([executable, 'mcr2', action, db, *argv], menv, ok=ok)
            return json.loads(result.stdout) if ok else result

        def file_digest(path):
            with path.open('rb') as stream:
                return hashlib.file_digest(stream, 'sha256').hexdigest()

        held = missing[0] / 'held.mbox'
        missing[2].rename(held)
        before = file_digest(missing[1])
        if args.baseline:
            assert not mcr(missing, 'open', 'Orchid')['stored']
        else:
            denied = command([executable, 'mcr2', 'open', missing[1], 'Orchid'], missing[3], ok=False)
            assert denied.returncode == 2
            assert file_digest(missing[1]) == before
            assert not (missing[0] / 'old.eml').exists()
        held.rename(missing[2])
        if args.baseline:
            assert not mcr(good, 'open', 'Orchid')['stored']
            command([executable, 'mcr2', 'restore', good[1],
                     mcr(good, 'open', 'Orchid')['item'], good[0] / 'old.eml'], good[3], ok=False)
            print('PASS baseline reproduced missing automatic migration')
            return

        for f in (good, missing):
            card = mcr(f, 'open', 'Orchid')
            assert card['stored']
            restored = f[0] / 'old.eml'
            mcr(f, 'restore', card['item'], restored)
            expected = f[2].read_bytes().split(b'\n', 2)[2].rstrip(b'\n').replace(b'\n', b'\r\n') + b'\r\n'
            assert restored.read_bytes() == expected
            assert hashlib.sha256(expected).hexdigest() == card['item']
            assert mcr(f, 'open', 'Orchid') == card
        print('PASS old MBOX migrated automatically, exact restore and missing-source retry')

        new_mbox = good[0] / 'new.mbox'
        new_mbox.write_bytes(good[2].read_bytes().replace(b'Orchid', b'Violet').replace(b'orchid', b'violet').replace(b'1501', b'1502'))
        assert good[4]('import', 'mbox', new_mbox)['n_new'] == 1
        for term in ('Orchid', 'Violet'):
            assert len(good[4]('search', term)['hits']) == 1
            card = mcr(good, 'open', term)
            assert card['stored']
            output = good[0] / (term + '.eml')
            mcr(good, 'restore', card['item'], output)
            assert hashlib.sha256(output.read_bytes()).hexdigest() == card['item']
            source = good[2] if term == 'Orchid' else new_mbox
            expected = source.read_bytes().split(b'\n', 2)[2].rstrip(b'\n').replace(b'\n', b'\r\n') + b'\r\n'
            assert output.read_bytes() == expected
        print('PASS Homebrew upgrade, old and new messages and repeated access')

        old_exe = prefix / 'Cellar/mailcrawl/0.11.0/bin/mailcrawl'
        rollback = good[0] / 'rollback.mbox'
        rollback.write_bytes(new_mbox.read_bytes().replace(b'Violet', b'Dahlia')
                             .replace(b'violet', b'dahlia').replace(b'1502', b'1503'))
        good[2].unlink()
        new_mbox.unlink()
        imported = command([old_exe, '--home', good[1].parent, '--config', good[0] / 'config.toml',
                            '--json', 'import', 'mbox', rollback, '--account', 'personal'], good[3])
        assert json.loads(imported.stdout)['n_new'] == 1
        card = mcr(good, 'open', 'Dahlia')
        assert card['stored']
        output = good[0] / 'rollback.eml'
        mcr(good, 'restore', card['item'], output)
        assert output.read_bytes() == rollback.read_bytes().split(b'\n', 2)[2].rstrip(b'\n').replace(b'\n', b'\r\n') + b'\r\n'
        print('PASS old binary wrote after upgrade, next access repaired only missing content')


if __name__ == '__main__':
    main()

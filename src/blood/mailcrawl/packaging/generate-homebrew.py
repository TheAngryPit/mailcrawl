#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Generate a private formula for one existing local native archive."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tarfile


REQUIRED = {
    'bin/mailcrawl',
    'bin/mlx-swift_Cmlx.bundle/Contents/Info.plist',
    'bin/mlx-swift_Cmlx.bundle/Contents/Resources/default.metallib',
    'notices/LICENSE', 'notices/LICENSE-CrawlKit', 'notices/LICENSE-OpenClaw',
    'notices/LICENSE-sqlite-vec', 'notices/fmt-LICENSE', 'notices/mlx-LICENSE',
    'notices/mlx-c-LICENSE', 'notices/mlx-swift-LICENSE',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--legacy-fixture', action='store_true',
                        help='allow the pre-media 0.11.0 upgrade fixture only')
    parser.add_argument('--recipe', type=Path, help='include the small reviewed setup scripts only')
    parser.add_argument('archive', type=Path, help='local package-native.sh archive')
    parser.add_argument('version', help='private numeric version, e.g. 0.1.0')
    parser.add_argument('output', type=Path, help='new file named mailcrawl.rb')
    args = parser.parse_args()
    if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', args.version):
        parser.error('version must be three numeric components')
    if args.output.name != 'mailcrawl.rb':
        parser.error('output must be named mailcrawl.rb')
    archive = args.archive.resolve(strict=True)
    if not archive.is_file() or not archive.name.endswith('.tar.gz'):
        parser.error('archive must be a regular .tar.gz file')
    required = REQUIRED | {
        'notices/nlohmann-json-LICENSE',
        'notices/metal-cpp-LICENSE',
        'notices/Blood-LICENSE',
        'notices/Blood-THIRD-PARTY-NOTICES.md',
        'notices/Blood-UNICODE-LICENSE.txt',
        'bin/mlx-vlm/worker.py', 'bin/mlx-vlm/encoder.py',
                           'bin/mlx-vlm/requirements-macos-arm64.txt'}
    if args.version != '0.11.0':
        required.add('bin/mailcrawl-gmail')
    if args.legacy_fixture:
        if args.version != '0.11.0':
            parser.error('the legacy fixture is only used for 0.11.0')
        required = REQUIRED
    allowed_dirs = {str(parent) for file in required for parent in PurePosixPath(file).parents}
    before = archive.stat()
    names = set()
    with tarfile.open(archive, 'r:gz') as package:
        for member in package:
            name = member.name.rstrip('/')
            path = PurePosixPath(name)
            if (not name or path.is_absolute() or '..' in path.parts or '.' in path.parts
                    or path.parts[0] not in ('bin', 'notices') or name in names
                    or not (member.isfile() or member.isdir())):
                raise ValueError(f'unsafe or duplicate archive member: {member.name}')
            if member.name != str(path) or name not in (allowed_dirs if member.isdir() else required):
                raise ValueError(f'unexpected native package member: {member.name}')
            names.add(name)
            if name in required and (not member.isfile() or member.size == 0):
                raise ValueError(f'empty or invalid required file: {name}')
    missing = required - names
    if missing:
        raise ValueError(f'archive missing required files: {sorted(missing)}')
    digest = hashlib.sha256()
    with archive.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            digest.update(chunk)
    after = archive.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError('archive changed while being inspected')
    url = json.dumps(archive.as_uri(), ensure_ascii=True)
    resource = helper = caveats = ''
    if args.recipe:
        recipe = args.recipe.resolve(strict=True)
        if args.legacy_fixture or recipe.stat().st_size > 65536:
            parser.error('invalid optional setup archive')
        files = {'setup-embeddings.py', 'fetch-mlx-vlm.py', 'provision-mlx-vlm.py',
                 'provider.py', 'local-engine.py', 'requirements-mlx-vlm.lock', 'OPTIONAL.md', 'LICENSE'}
        checksum = hashlib.sha256(recipe.read_bytes()).hexdigest()
        with tarfile.open(recipe, 'r:gz') as bundle:
            for member in bundle:
                if member.isdir() and member.name == 'recipe':
                    continue
                base = PurePosixPath(member.name).name
                if (not member.isfile() or base not in files or member.name != 'recipe/' + base
                        or member.size > 65536):
                    parser.error('unexpected optional payload')
                expected = Path(__file__).with_name(base) if base != 'LICENSE' else Path(__file__).resolve().parents[4] / 'LICENSE'
                if bundle.extractfile(member).read() != expected.read_bytes():
                    parser.error('setup source mismatch: ' + base)
                files.remove(base)
        if files:
            parser.error('incomplete setup archive')
        resource = f'''  resource "optional-setup" do
    url {json.dumps(recipe.as_uri())}
    sha256 "{checksum}"
  end

'''
        helper = '''    (libexec/"optional").install resource("optional-setup")
    (bin/"mailcrawl-embeddings").write <<~EOS
      #!/bin/sh
      if command -v python3.12 >/dev/null 2>&1; then
        interpreter=python3.12
      elif command -v python3 >/dev/null 2>&1; then
        interpreter=python3
      else
        echo "Optional setup needs Python 3. Keyword search is already available." >&2
        exit 2
      fi
      exec "$interpreter" -I -B "#{libexec}/optional/setup-embeddings.py" "$@"
    EOS
    chmod 0755, bin/"mailcrawl-embeddings"
'''
        caveats = '''  def caveats
    <<~EOS
      Keyword search is ready. No model was installed.
      To search by meaning, run mailcrawl-embeddings (Python 3).
      Choose a trusted text service or optional MLX-VLM for media (Python 3.12).
      Downloads require approval. Agents start with mailcrawl-embeddings status.
    EOS
  end

'''
    formula = f'''# Private local formula; the archive must remain at this URL.
class Mailcrawl < Formula
  desc "Private MailCrawl Blood experiment"
  url {url}
  sha256 "{digest.hexdigest()}"
  version "{args.version}"

  depends_on arch: :arm64
  depends_on :macos

{resource}  def install
    libexec.install "bin", "notices"
    (bin/"mailcrawl").write_env_script libexec/"bin/mailcrawl", {{}}
    bin.install_symlink libexec/"bin/mailcrawl-gmail" if (libexec/"bin/mailcrawl-gmail").exist?
{helper}  end

{caveats}  test do
    assert_match "usage: mailcrawl", shell_output("#{{bin}}/mailcrawl --help")
  end
end
'''
    with args.output.open('x', encoding='utf-8') as out:
        out.write(formula)
    print(f'Created {args.output}; SHA-256 {digest.hexdigest()}')


if __name__ == '__main__':
    main()

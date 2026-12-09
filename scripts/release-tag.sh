#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
tag="${1:?usage: scripts/release-tag.sh <tag>}"
version="$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' "$ROOT/mailcrawl/version.py")"
if [[ -z "$version" ]]; then
  echo "mailcrawl/version.py has no VERSION" >&2
  exit 1
fi
if [[ "$tag" != "v$version" ]]; then
  echo "tag $tag does not match mailcrawl/version.py VERSION $version; tag v$version instead" >&2
  exit 1
fi
echo "$version"

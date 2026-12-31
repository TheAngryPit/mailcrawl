#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
[[ "$(uname -m)" == arm64 && "$(sw_vers -productVersion)" == 15.* ]]
sw_vers
archive="${1:?absolute package path required}"
[[ "$archive" == /* && "$2" =~ ^[a-f0-9]{64}$ ]]
printf '%s  %s\n' "$2" "$archive" | shasum -a 256 -c -
root="$(mktemp -d /private/tmp/mailcrawl-p10.XXXXXXXX)"
trap 'rm -rf -- "$root"' EXIT
tar -C "$root" -xzf "$archive"
binary="$root/bin/mailcrawl"
./ci/check-deployment.sh "$binary"
codesign --verify --strict "$binary"
./verify-native.sh "$binary"
python3 -B verify-profile.py "$binary"
python3 -B verify-adapter.py "$binary"

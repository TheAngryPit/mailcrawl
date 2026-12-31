#!/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
umask 077
cd "$(dirname "$0")"
: "${LIBRARY_PATH:?Use the same native libraries as build-native.sh}"
lab="$(mktemp -d /private/tmp/mailcrawl-demand.XXXXXXXX)"
trap 'rm -r -- "$lab"' EXIT
mkdir "$lab/db"
cp ./*.blood package.lock "$lab/"
cp -R inference-native inference-cli embedding-helper "$lab/"
# Leave a witness before model load, even if a caller swallows the worker error.
python3 -B - "$lab" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
p = root / 'main.blood'
src = p.read_text()
needle = 'inference.child_main()?;return'
assert src.count(needle) == 1
p.write_text(src.replace(needle, f'let fd=create_private("{root}/spawned")?;std.sys.Fs.close_quiet(move fd);return'))
PY
(
    cd "$lab"
    blood --frozen pkg fetch --offline
    blood --db "$lab/db" --frozen build mailcrawl.main --release -o "$lab/mailcrawl"
    codesign -f -s - "$lab/mailcrawl"
)
python3 -B verify-engine-api.py "$lab/mailcrawl" "$lab/spawned"

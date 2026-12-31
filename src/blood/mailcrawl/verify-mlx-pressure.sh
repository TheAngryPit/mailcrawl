#!/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
umask 077
cd "$(dirname "$0")"
: "${LIBRARY_PATH:?Use the same native libraries as build-native.sh}"
test "$#" = 2
binary="$(realpath "$1")"
model="$(realpath "$2")"
lab="$(mktemp -d /private/tmp/mailcrawl-mlx-pressure.XXXXXXXX)"
trap 'rm -r -- "$lab"' EXIT
mkdir "$lab/bin" "$lab/db"
cp ./*.blood package.lock "$lab/"
cp -R inference-native inference-cli embedding-helper "$lab/"
cp -R "$(dirname "$binary")/mlx-swift_Cmlx.bundle" "$lab/bin/"
# Inject a warning only in the disposable worker, after its first Metal evaluation.
python3 -B - "$lab/inference-native" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1])
policy = root / "budget.blood"
s = policy.read_text()
assert s.count("fn checkpoint()") == 1
policy.write_text(s.replace("fn checkpoint()", "fn checkpoint() needs {MLX} fails {std.Malformed} { observe(false)? }\nfn observe(warning:bool)").replace("!admits(level[0],", "!admits(if warning {2} else {level[0]},"))
graph = root / "mlx.blood"
s = graph.read_text()
assert s.count(" checkpoint()?") == 1
graph.write_text(s.replace(" checkpoint()?", " observe(true)?"))
PY
(
    cd "$lab"
    blood --frozen pkg fetch --offline
    blood --db "$lab/db" --frozen build mailcrawl.main --release -o "$lab/bin/mailcrawl"
    codesign -f -s - "$lab/bin/mailcrawl"
)
python3 -B verify-mlx-budget.py "$binary" "$model" "$lab/bin/mailcrawl"

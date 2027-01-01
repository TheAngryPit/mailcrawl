#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
umask 077
[[ $# == 1 && -d "$1" ]] || { echo 'Usage: verify-package.sh BUILD_BIN' >&2; exit 2; }
input="$(cd "$1" && pwd -P)"
cd "$(dirname "$0")"
work="$(mktemp -d /private/tmp/native-check.XXXXXXXX)"
trap 'rm -rf -- "$work"' EXIT
mkdir "$work/home" "$work/relocated"
export HOME="$work/home" TMPDIR="$work" HF_HUB_OFFLINE=1
unset GH_TOKEN GITHUB_TOKEN JEV_API_KEY TYPESAFE_API_KEY HF_TOKEN MAILCRAWL_HOME OPENAI_API_KEY ANTHROPIC_API_KEY
./package-native.sh "$input" "$work/candidate.tar.gz"
tar -C "$work/relocated" -xzf "$work/candidate.tar.gz"
binary="$work/relocated/bin/mailcrawl"
codesign --verify --strict "$binary"
codesign --verify --strict "$work/relocated/bin/mailcrawl-gmail"
test -x "$work/relocated/bin/mailcrawl-gmail"
python3 -B verify-gmail.py "$binary"
python3 -B verify-sources.py "$binary"
python3 -B verify-byoc.py "$binary"
test -s "$work/relocated/notices/LICENSE-CrawlKit"
test -s "$work/relocated/bin/mlx-swift_Cmlx.bundle/Contents/Resources/default.metallib"
for file in worker.py encoder.py requirements-macos-arm64.txt; do
    cmp "$input/mlx-vlm/$file" "$work/relocated/bin/mlx-vlm/$file"
done
python3 -B - "$work/relocated/bin/mlx-vlm" <<'PYCODE'
import ast
from pathlib import Path
import sys
for name in ("worker.py", "encoder.py"):
    path = Path(sys.argv[1]) / name
    ast.parse(path.read_bytes(), filename=str(path))
PYCODE
./verify-native.sh "$binary"
for check in profile isolation adapter installed knowledge parity; do
    python3 -B "verify-$check.py" "$binary"
done
python3 -B verify-scale.py "$binary" --dry-run
if [[ -n "${MAILCRAWL_MLX_MODEL:-}" ]]; then
    python3 -B verify-batches.py "$binary" mlx8 "$MAILCRAWL_MLX_MODEL"
else
    echo 'No MLX model supplied. Inference verification remains outstanding.'
fi

if [[ -n "${MAILCRAWL_VLM_MODEL:-}" ]]; then
    python3 -B verify-vlm-migration.py "$binary"
fi

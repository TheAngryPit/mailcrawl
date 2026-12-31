#!/usr/bin/env bash
set -euo pipefail

if [[ $# != 2 ]]; then
    echo "Usage: $0 RECIPE.tar.gz NATIVE_BINARY" >&2
    exit 2
fi
archive="$(cd "$(dirname "$1")" && pwd -P)/$(basename "$1")"
binary="$(cd "$(dirname "$2")" && pwd -P)/$(basename "$2")"
script_dir="$(cd "$(dirname "$0")" && pwd -P)"
[[ -f "$archive" && -x "$binary" ]]
[[ "$(uname -s)" == Darwin && "$(uname -m)" == arm64 && "$(sw_vers -productVersion)" == 15.* ]]
sw_vers
command -v python3.12 >/dev/null
command -v uv >/dev/null

root="$(mktemp -d /private/tmp/mailcrawl-optional.XXXXXXXX)"
trap 'rm -rf -- "$root"' EXIT
export HOME="$root/home" TMPDIR="$root/tmp" UV_CACHE_DIR="$root/uv-cache"
mkdir -m 700 "$HOME" "$TMPDIR"
unset MAILCRAWL_VLM_PYTHON MAILCRAWL_VLM_MODEL MAILCRAWL_VLM_SCRATCH MAILCRAWL_VLM_PACKAGES
mkdir "$root/input"
tar -C "$root/input" -xzf "$archive"
setup="$root/input/recipe/setup-embeddings.py"
[[ -f "$setup" ]]
managed="$HOME/Library/Application Support/MailCrawl/eg2-v1"

set +e
python3.12 -I -B "$setup" </dev/null >"$root/missing.out" 2>&1
status=$?
set -e
[[ $status == 2 ]]
grep -q 'No download' "$root/missing.out"
[[ ! -e "$managed" ]]
set +e
python3.12 -I -B "$setup" --check </dev/null >"$root/check-missing.out" 2>&1
status=$?
set -e
[[ $status == 2 && ! -e "$managed" ]]

python3.12 -I -B "$setup" --install </dev/null
python3.12 -I -B "$setup" --check </dev/null
source "$managed/activate.sh"
[[ "$MAILCRAWL_VLM_PYTHON" == "$managed/env/bin/python" ]]
[[ "$MAILCRAWL_VLM_MODEL" == "$managed/model" ]]
[[ "$MAILCRAWL_VLM_SCRATCH" == "$managed/scratch" ]]
python3.12 -I -B "$setup" </dev/null
python3.12 -I -B "$setup" --check </dev/null
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 \
    "$MAILCRAWL_VLM_PYTHON" -I -B "$script_dir/verify-metal-package.py" "$binary" "$MAILCRAWL_VLM_MODEL"
echo 'Optional setup, reuse and synthetic Metal package verification passed.'

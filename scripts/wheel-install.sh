#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
if (( $# > 1 )) || { (( $# == 1 )) && [[ ! -f "$1" ]]; }; then
  echo "usage: scripts/wheel-install.sh [path/to/mailcrawl.whl | path/to/mailcrawl.tar.gz]" >&2
  exit 2
fi
artifact="${1:-$root}"
[[ "$artifact" == /* ]] || artifact="$PWD/$artifact"

run="$(mktemp -d /tmp/mailcrawl-install.XXXXXXXX)"
trap 'rm -rf -- "$run"' EXIT
export HOME="$run/home"
mkdir "$HOME" "$run/empty"
cd "$run"
python3 -m venv venv
if (( $# == 0 )); then
  venv/bin/python -m pip install --no-deps "$root"
else
  case "$artifact" in
    *.tar.gz)
      python3 -m pip wheel --no-build-isolation --no-index --no-deps --wheel-dir wheels "$artifact"
      set -- wheels/*.whl
      [[ $# == 1 && -f "$1" ]] || exit 1
      artifact="$1"
      ;;
    *.whl) ;;
    *) echo "expected a wheel or source archive" >&2; exit 2 ;;
  esac
  venv/bin/python -m pip install --no-index --no-deps "$artifact"
fi

cd empty
"$run/venv/bin/python" -I - "$root/README.md" <<'PY'
import json
from pathlib import Path
import re
import subprocess
import sys

import mailcrawl

venv = Path(sys.prefix)
if not Path(mailcrawl.__file__).is_relative_to(venv) or not (venv / "bin/mailcrawl").is_file():
    sys.exit("Missing installed mailcrawl package or CLI")
readme = Path(sys.argv[1]).read_text(encoding="utf-8")
match = re.search(r"^## Quick start\n[^#]*?^```bash\n(.*?)^```$", readme, re.M | re.S)
if not match:
    sys.exit("README quick start block is missing")
block = match[1]


def run_example(script, expected_exit):
    env = {"HOME": str(venv.parent / "home"), "PATH": f"{venv}/bin:/usr/bin:/bin"}
    result = subprocess.run(["/bin/bash", "-c", script], env=env, text=True, stdout=subprocess.PIPE)
    print(result.stdout, end="")
    if result.returncode != expected_exit:
        sys.exit(f"README quick start exited {result.returncode}, expected {expected_exit}")
    rows = [json.loads(line) for line in result.stdout.splitlines()]
    if Path(rows[0]["database"]).parent.parent.exists() or any(Path.cwd().iterdir()):
        sys.exit("README quick start left files behind")
    return rows


rows = run_example(block, 0)
init, first, search, listing, repeat = rows
if not all(row["ok"] is True for row in rows):
    sys.exit("README command failed")
if first["n_new"] != 1 or repeat["n_new"] != 0 or repeat["n_dup"] != 1:
    sys.exit("Expected one import followed by one duplicate")
if len(search["hits"]) != 1 or "proposal-v7.pdf" not in search["hits"][0]["snippet"]:
    sys.exit("Expected one search hit for proposal-v7.pdf")
if len(listing["threads"]) != 1 or listing["threads"][0]["msg_count"] != 1:
    sys.exit("Expected one conversation with one message")

missing = block.replace('cat > "$work/sample.mbox"', 'cat > /dev/null', 1)
init, error = run_example(missing, 1)
if not init["ok"] or error.get("error") != "missing_file":
    sys.exit("Expected import to stop at the missing sample")
PY

PATH="$run/venv/bin:$PATH" "$run/venv/bin/python" -I "$root/scripts/check-upgrade.py"

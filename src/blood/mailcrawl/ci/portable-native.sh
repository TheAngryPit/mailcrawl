#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
umask 077
root="$(cd "$(dirname "$0")/.." && pwd -P)"
[[ "$(uname -sm)" == "Darwin arm64" ]] || { echo 'Requires macOS on Apple silicon' >&2; exit 1; }
[[ "$(blood --version)" == 'blood 0.0.26 '* ]] || { echo 'Requires Blood 0.0.26' >&2; exit 1; }
lab="$(mktemp -d "${TMPDIR:-/tmp}/mailcrawl-portable.XXXXXXXX")"
trap 'rm -rf -- "$lab"' EXIT
mkdir "$lab/src" "$lab/db"
cp "$root/system_labels.blood" "$root/ci/labels_tests.blood" "$lab/src/"
cp "$root"/raw_{codec,blocks}.blood "$root"/pst_{ndb,ndb_tests,blocks,tables,heap,rtf,rtf_text}.blood "$lab/src/"
awk 'NR == 1 { print; next } /^shareable extern service SQLite/ { copying=1 } copying { print; if ($0 == "}") exit }' "$root/db.blood" > "$lab/src/sqlite.blood"
awk '
    NR == 1 { print }
    /^shareable extern service Unicode |^fn decode_legacy[(]|^priv fn require[(]/ { copying=1 }
    copying { print; if ($0 == "}") copying=0 }
' "$root/unicode.blood" "$root/mime.blood" > "$lab/src/charset.blood"
cp "$root/ci/sqlite_tests.blood" "$lab/src/"
cat > "$lab/src/package.blood" <<'PACKAGE'
Package {
 name: "mailcrawl-ci"
 ffi: Ffi {
  symbols: ["sqlite3_*", "ucnv_convert", "u_charType", "u_isalnum", "unorm2_*", "u_strFoldCase", "u_strToLower", "ucol_open", "ucol_strcollUTF8", "ucol_close"]
  common: Link { libs: ["sqlite3", "icucore"] }
 }
}
PACKAGE
cd "$lab/src"
blood --db "$lab/db" test --engine native

cd "$lab"
mkdir inference-native inference-cli
cp "$root"/inference-native/*.blood inference-native/
cp "$root"/inference-cli/*.blood inference-cli/
printf '%s\n' 'Workspace { members: ["inference-native", "inference-cli"] }' > workspace.blood
cd inference-cli
blood --db "$lab/inference-db" check

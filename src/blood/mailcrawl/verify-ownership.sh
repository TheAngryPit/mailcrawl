#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
umask 077
cd "$(dirname "$0")"
lab="$(mktemp -d "${TMPDIR:-/tmp}/mailcrawl-ownership.XXXXXXXX")"
trap 'rm -rf -- "$lab"' EXIT
mkdir -p "$lab/src/inference-native" "$lab/src/inference-cli" "$lab/src/embedding-helper"
cp ./*.blood package.lock "$lab/src/"
cp ./inference-native/*.blood "$lab/src/inference-native/"
cp ./inference-cli/*.blood "$lab/src/inference-cli/"
cp ./embedding-helper/*.blood "$lab/src/embedding-helper/"
cd "$lab/src"

check() {
    blood --db "$lab/db" --frozen check
}

reject() {
    local reason="$1" example="$2"
    cat >ownership_probe.blood <<EOF
namespace mailcrawl
fn ownership_probe(mut db:Connection) needs {SQLite,std.Unsafe} fails {SqlError} {
    $example
}
EOF
    if check >"$lab/diagnostic" 2>&1; then
        echo "Compiler accepted $example" >&2
        exit 1
    fi
    if ! grep -F "rejected $reason:" "$lab/diagnostic" | grep -Fq 'ownership_probe'; then
        cat "$lab/diagnostic" >&2
        exit 1
    fi
    printf 'Rejected %s with %s\n' "$example" "$reason"
}

check
open='let c=mailcrawl.rows.open(db,"SELECT 1")?'
close='mailcrawl.rows.Cursor.close(move c)'
reject linear_not_consumed "$open; let _=c.next()?"
reject use_after_move "$open; $close; $close"
reject use_after_move "$open; $close; let _=c.next()?"
reject privacy_violation "$open; match move c {.Statement {handle}=>{let _=SQLite.finalize(handle)}}"
reject privacy_violation "let c:mailcrawl.rows.Cursor=.Statement {handle:1}; $close"
reject linear_not_consumed 'let p=semantic_stream(db,false,"")?; let _=p.ready'
reject call_aliases 'mailcrawl.rows.read(mut db,"SELECT ?","a") {q,_=>let _=q.next()?;exec(mut db,"SELECT 1",[])?}?'
reject view_escapes 'let row=mailcrawl.rows.read(mut db,"SELECT ?","a") {q,_=>move q}?; let _=row.next()?'
reject privacy_violation 'mailcrawl.rows.read(mut db,"SELECT ?","x") {q,_=>match q {.Bound {handle}=>{let _=SQLite.step(handle)}}}?'
reject privacy_violation 'match db.cache {.Ready {entries,..}=>{if entries.len()>0 {let _=SQLite.step(entries[0].handle)}}}'
reject not_copyable 'let _=db.cache.clone()'

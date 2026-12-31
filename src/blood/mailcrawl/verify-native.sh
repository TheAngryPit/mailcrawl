#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
umask 077
binary="$1"
test -x "$binary"
lab="$(mktemp -d /private/tmp/mailcrawl-p10.XXXXXXXX)"
trap 'rm -rf "$lab"' EXIT
printf 'Runtime probe %s\n' "$lab"
mkdir "$lab/home"
cat > "$lab/demo.mbox" <<'MAIL'
From 1501@xxx Thu Jan 02 10:00:00 +0000 2020
X-GM-THRID: 1501
X-Gmail-Labels: Caixa de entrada
From: Sender <sender@example.com>
To: Owner <owner@example.com>
Subject: Orchid notes
Message-ID: <m1501@example.com>
Date: Thu, 02 Jan 2020 10:00:00 +0000
Content-Type: text/plain; charset=UTF-8

The next orchid is red.

MAIL

probe() {
    local output="$1"
    shift
    /usr/bin/env -i HOME="$lab/home" PATH=/nonexistent "$binary" \
        --home "$lab/db" --config "$lab/settings.toml" --json "$@" --account personal > "$lab/$output.json"
    /usr/bin/plutil -extract ok raw -expect bool -o - "$lab/$output.json" | grep -qx true
}
field() {
    local value
    value="$(/usr/bin/plutil -extract "$2" raw -o - "$lab/$1.json")"
    [[ "$value" == "$3" ]] || { printf '%s %s was %s, expected %s\n' "$1" "$2" "$value" "$3" >&2; exit 1; }
}
probe init init --email owner@example.com
cat >> "$lab/settings.toml" <<'TOML'

[inference]
embeddings = true
search-embedding = true
embedder = "fake"
TOML
probe first import mbox "$lab/demo.mbox"
probe repeat import mbox "$lab/demo.mbox"
probe status stats
cp "$(dirname "$0")/../../../testdata/rules-v0.json" "$lab/rules-input.json"
probe rules rules --rules "$lab/rules-input.json" --as-of 1780272000
probe vectors embed
probe nochange embed
probe search search --semantic orchid
probe decision decide --thread 5dd --state reference --lane imbox --source-detail synthetic --as-of 1780272001
probe undo review undo --thread 5dd --as-of 1780272002
probe rehearsal upgrade --check
probe preview forget
field first n_new 1
field repeat n_new 0
field repeat n_dup 1
field vectors embedded 1
field nochange embedded 0
field search hits.0.gmail_message_id 5dd
field decision decisions.0.changed true
field decision decisions.0.state reference
field undo decisions.0.origin rule
field undo decisions.0.state needs_review
field rehearsal after 18
field preview applied false
field preview messages 0
printf 'Runtime verified in disposable lab %s\n' "$lab"

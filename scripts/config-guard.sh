#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -u

real="${HOME}/.config/mailcrawl/config.toml"
digest() { shasum -a 256 "$1" | cut -d' ' -f1; }

before="absent"
if [ -e "$real" ]; then
  saved="$(mktemp)" || exit 1
  if ! cp -p "$real" "$saved"; then
    echo "config-guard: could not read $real before the run." >&2
    exit 1
  fi
  before="$(digest "$saved")"
fi

"$@"
status=$?

after="absent"
if [ -e "$real" ]; then
  if ! after="$(digest "$real")" || [ -z "$after" ]; then
    echo "config-guard: could not read $real after the run, so it cannot tell whether a test wrote it." >&2
    exit 1
  fi
fi

if [ "$after" != "$before" ]; then
  if [ "$before" = "absent" ]; then
    echo "config-guard: the run created the real config at $real. Remove it if no one else made it, and pass --config <temp home>/config.toml to every mailcrawl call in tests (R17)." >&2
  else
    echo "config-guard: the real config at $real changed during the run. It was left as it is; its content before the run is in $saved. Pass --config <temp home>/config.toml to every mailcrawl call in tests (R17)." >&2
  fi
  exit 1
fi

[ "$before" = "absent" ] || rm -f "$saved"
exit "$status"

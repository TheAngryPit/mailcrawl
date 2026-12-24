# Open an older archive

## Sub-features

Migrate on first writable open and leave a single private backup for recovery.

## How to get to it (user POV)

Run `mailcrawl --json stats --account personal`, then `mailcrawl --json upgrade --account personal`.

## Driving it with verify-upgrade

Run `.agents/skills/verify-mailcrawl/bin/verify-upgrade`. Require two messages
from `stats` and a schema 18 observation with `m1`, `m2` and the synthetic cursor
before explicit validation. That validation must report 18 to 18 and name the
one snapshot present on disk.

## Gotchas

Running explicit migration first hides a broken automatic open. The installed
drive checks one completed chain. For competing opens, interrupted commits and
backup permissions run `python3 -m unittest tests.test_upgrade`.

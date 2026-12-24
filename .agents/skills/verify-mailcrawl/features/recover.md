# Recover into a separate directory

## Sub-features

Restore the original schema and keep the live archive usable.

## How to get to it (user POV)

Choose a filename from `mailcrawl --json upgrade --account personal --list-backups`.
Run `mailcrawl recover --account personal --backup "$filename" --output-dir recovered`
with a new destination.

## Driving it with verify-upgrade

Run `.agents/skills/verify-mailcrawl/bin/verify-upgrade`. It selects the backup
returned by explicit validation. After `recover`, look for two independent
observations in `installed.log`. The recovered schema is 11 and the active one
is 18. Both must contain exactly `m1`, `m2` and the original synthetic checkpoint.

## Gotchas

A writable open on the restored copy can immediately migrate it. Inspect it
read-only. Run `python3 -m unittest tests.test_upgrade` for listing with a missing
original, refusing an existing destination and rejecting an altered snapshot.

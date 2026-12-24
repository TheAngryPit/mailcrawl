# Rehearse an upgrade

## Sub-features

Preview a migration and leave the archive and config intact.

## How to get to it (user POV)

Run `mailcrawl --json upgrade --account personal --check` before the next writable open.

## Driving it with verify-upgrade

Run `.agents/skills/verify-mailcrawl/bin/verify-upgrade`. In `installed.log` find
the rehearsal after `init`. Expect 11 to 18 with no backups. Check the before and
after hashes, then the read-only schema 11 observation, both message IDs and the cursor.

## Gotchas

The fixture models a schema 11 archive. Without it, a current database only proves a
no-op. SQLite may create a shared-memory file and an empty WAL. A new copy,
a changed input or a nonempty WAL fails this rehearsal.

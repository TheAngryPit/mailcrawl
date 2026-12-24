# Install MailCrawl

Pick one installation method. The [quick start](../README.md#quick-start) works from any directory after installation. It includes a fictional email and cleans up its own archive.

## Homebrew

On macOS or Linux with Homebrew, run `brew install theangrypit/tap/mailcrawl`. The [formula](https://github.com/TheAngryPit/homebrew-tap/blob/main/Formula/mailcrawl.rb) installs a source archive from [GitHub Releases](https://github.com/TheAngryPit/mailcrawl/releases). Match its version and SHA-256 to the release. GitHub lists build attestations alongside the release assets.

Run `brew list --versions mailcrawl` to see the installed version. Run `command -v mailcrawl` if you have multiple copies.

## From source

Use Python 3.11.10 or later with SQLite FTS5, pip and venv. The example requires the v0.2.3 tag on [GitHub Releases](https://github.com/TheAngryPit/mailcrawl/releases). For a development checkout you already have, start at the virtual environment step in its root.

```bash
git clone --branch v0.2.3 https://github.com/TheAngryPit/mailcrawl.git
cd mailcrawl
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install .
mailcrawl --help
```

Activate the same environment in each new shell. Run `python3 -m pip show mailcrawl` to check the installed version. To try a different revision, use a separate environment. A checkout can contain commands that the public release lacks.

For PDF text extraction, install Poppler's `pdftotext`. For semantic search and image embeddings, install `python3 -m pip install '.[vectors]'` in the checkout. Optional dependencies and models can require downloads. See [third-party notices](../THIRD_PARTY_NOTICES.md).

## Upgrade or roll back

Homebrew replaces the executable with `brew upgrade theangrypit/tap/mailcrawl`. For a source install, install the chosen tag in a fresh environment. Check which executable your scheduled jobs use. Jobs pinned to a different virtual environment keep using that version.

MailCrawl 0.2.3 introduces these safeguards. They run in MailCrawl for each archive you open, including a custom `--home`. Homebrew never scans your accounts. An archive that already uses the current schema needs no migration or automatic backup.

1. Pause scheduled imports and other writers. Keep an independent private backup of the entire archive and config, including raw files. Allow space for a database copy and SQLite's transaction files. A rehearsal can need two copies.
2. Install the update. To rehearse on a disposable copy before the next write, run `mailcrawl --json upgrade --account personal --check`. The report shows the current and proposed schema numbers. Check each account separately.
3. Run `mailcrawl --json upgrade --account personal` to apply and validate now, or let the next writable open do it automatically. Even `stats` opens for writing. Read-only CrawlBar status and doctor commands leave migration to the writer.
4. Check the message counts and resume the jobs. If migration fails, MailCrawl rolls back the transaction. Resolve the cause, such as a full disk or inaccessible backup directory, and retry. A newer, unsupported schema needs a compatible executable.

For a custom archive put `--home "$archive"` before the command in every example. To find a snapshot even if the live database is missing, run the first command below. Substitute one of the returned filenames in the second.

```bash
mailcrawl --json upgrade --account personal --list-backups
mailcrawl recover --account personal --backup "$filename" --output-dir ./recovered
```

Recovery verifies the checksum, account, schema and SQLite integrity. It restores only the database at the old schema into a **new** directory. Existing directories are refused. Keep the current archive to reconcile later messages. Use the matching older executable with the restored copy if you need to roll back. Opening it for writing with the new executable migrates it again. Restore raw files and config from your independent backup as needed.

For a linked database, the snapshots live beside the real database and use the selected account alias. Keep the link in place for backup discovery. If you have moved the database, use the original storage location as `--home` to find snapshots.

A forced shutdown can leave a private directory named `.mailcrawl-rehearsal-ALIAS-…` beside the database. Stop all archive jobs and check that no rehearsal is running. Inspect the directory and remove only the abandoned rehearsal for that account. Never delete the active database or its SQLite sidecars.

Treat `.mailcrawl-backups/` beside the database as private mail. Snapshots can contain messages, derived data and sync checkpoints. They survive `forget` and uninstall. Remove obsolete copies under your retention policy. The checksum detects changes to a file, and does not authenticate its origin.

## Uninstall

Stop schedules and disconnect clients first. If you linked Gmail, follow [disconnect and forget](GMAIL.md#disconnect-and-forget) while the CLI is still available.

Run `brew uninstall mailcrawl` for Homebrew. For a Python installation, activate the environment and run `python3 -m pip uninstall mailcrawl`. These remove the program. Your [archive and config](IMPORTING.md#choose-an-account) are separate, as are exports, backups, agent conversations and Knowledge pages.

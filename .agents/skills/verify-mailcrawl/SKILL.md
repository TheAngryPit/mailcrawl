---
name: verify-mailcrawl
description: Drive the installed MailCrawl CLI through archive rehearsal, automatic migration and recovery. Use for upgrade changes, package checks and rollback investigations with synthetic mail.
---

# Verify MailCrawl

## Launch

Run from the MailCrawl repository root with Python 3.11.10 or later, SQLite with
FTS5 and trigram support, Git, Bash, tar and sha256sum. The active Python needs
pip, venv and setuptools 77 or later. Keep the product sources clean. The helper
builds the committed product at HEAD and runs the working tree's checks.

```bash
.agents/skills/verify-mailcrawl/bin/verify-upgrade
```

This one command runs Doctor, builds a wheel offline, installs it in an empty
environment and runs the README import, search and duplicate check before the
[archive journey](features/README.md). Readiness requires a working installed
CLI and successful import. There is no daemon, account login or real archive.
Each run has its own home, evidence directory and short-lived CLI processes.

## Doctor

For a read-only repository check before a drive, run the native Doctor.

```bash
export REPO_ROOT="$(git rev-parse --show-toplevel)"
export EVIDENCE_DIR="$(mktemp -d /tmp/mailcrawl-doctor.XXXXXXXX)"
.cursor/skills/verify-mailcrawl/bin/mailcrawl-verify doctor
```

Require `doctor ok` and `spec.sha256`. The upgrade helper repeats this in its
own evidence directory, records HEAD, Python, SQLite, setuptools and pip, and
stops on tracked product changes. A successful Doctor alone proves no migration.
If a prerequisite is missing, report the failing command and stop.

## Drive

Use the Launch command once for all three stages. Read the [feature map](features/README.md)
before interpreting a failure. The runner uses `scripts/wheel-install.sh` and
`scripts/check-upgrade.py`. Only the synthetic legacy fixture is seeded through
SQLite. All user actions run through the installed command with an explicit
archive home. Never point the fixture at a personal archive.

For other surfaces use the [existing project runner](../../../.cursor/skills/verify-mailcrawl/SKILL.md)
and its [full map](../../../.cursor/skills/verify-mailcrawl/features/README.md).
For the full local gate run `make check && scripts/proof.sh`.

## Evidence

Use the fresh directory printed as `Evidence /tmp/mailcrawl-upgrade-proof.…`.
Keep `doctor.log`, `build-doctor.log`, `build.log`, `inputs.sha256`, `installed.log`,
`installed.err`, `drive.log`, `cleanup.log` and `exit`. Require a zero process exit,
a zero in `exit` and a final JSON record with `verified` true in `installed.log`.
Inspect the CLI arguments, stdout, stderr and exit codes alongside the file
hashes and independent SQLite reads. Missing or partial logs are inconclusive.
The native summary covers spec integrity only. The installed log owns the
upgrade verdict. This drive proves a local wheel, not a Homebrew upgrade,
production mailbox sync, remote CI or a published release.

## Cleanup

The helper removes its temporary build and virtual environment on ordinary
success and failure. The archive fixture uses a separate temporary directory.
The native cleanup runs on exit. Verify the logs and exit file still exist.
Keep the printed directory for evidence. For a standalone Doctor run use
`.cursor/skills/verify-mailcrawl/bin/mailcrawl-verify cleanup` in the same shell.
Never remove a shared archive or stop a process by name.

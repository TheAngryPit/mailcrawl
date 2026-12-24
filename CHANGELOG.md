# MailCrawl changes

## 0.2.3

### Upgrade an archive

An interrupted upgrade could leave an archive partway through a chain of migrations. MailCrawl now saves a private SQLite snapshot and applies all steps in one transaction. It checks database integrity, message and thread identities, and sync checkpoints before committing. A failure rolls back the transaction.

Homebrew updates the executable. MailCrawl upgrades each older archive on its first writable open, including `stats`. Archives already on schema 18 need no migration or automatic backup.

### Rehearse or recover

- Run `mailcrawl --json upgrade --account personal --check` to rehearse on a temporary copy.
- Run `mailcrawl --json upgrade --account personal --list-backups` to find snapshots even if the original is missing.
- Use `mailcrawl recover` to verify a snapshot and restore its database into a new directory. Keep an independent backup of raw files and configuration.

Treat `.mailcrawl-backups/` as private mail. Copies survive `forget` and uninstall. Review their retention separately. See the [upgrade and recovery guide](docs/INSTALL.md#upgrade-or-roll-back).

Gmail access remains read-only. This update requires no new connection or Google permission.

# MailCrawl changes

## 0.12.0 (unreleased)

### Keep Outlook connected on macOS

Outlook can now save its refresh token in the login Keychain when MailCrawl runs with a private home directory. Scheduled syncs use the same Keychain after login.

### Check a connection before importing mail

Use `mailcrawl setup` for provider instructions. The optional `--verify` check tests Google or Microsoft mailbox identity or IMAP folder access without saving a connection or starting sync.

### Search several accounts at once

Run `mailcrawl search QUERY --all` in a profile containing the accounts you
want to search. Matching copies share a result when both Message-ID and raw
hash match. Each result includes the account and archive key for each copy.
Use `--account` to stay within one mailbox.

### Choose where mail comes from

The macOS build adds Google desktop OAuth, Microsoft Graph and IMAP. Existing
Executor connections keep their own checkpoints. Composio is experimental.
Use the [connection guide](src/blood/mailcrawl/gmail-auth/README.md) to
choose a provider before the first sync. No login starts during installation.

Use `discover --root DIRECTORY` to inspect local exports before importing.
Supported inputs include EML, EMLX, Apple Mail folders, Maildir, Thunderbird
mailboxes and MBOX.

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

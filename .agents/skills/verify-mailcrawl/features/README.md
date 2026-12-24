# MailCrawl archive verification

Run `.agents/skills/verify-mailcrawl/bin/verify-upgrade` from the repository root.
One installed CLI journey checks these stages in order, against the same archive.

1. [Rehearse](rehearse.md) and check which files changed.
2. [Open and upgrade](upgrade.md) and verify the persisted schema before another writer runs.
3. [Recover](recover.md) into a separate directory and recheck both copies.

Use [Launch and Doctor](../SKILL.md) for prerequisites and evidence. The
[repository map](../../../../.cursor/skills/verify-mailcrawl/features/README.md)
owns import, search, rules and the other existing drives.

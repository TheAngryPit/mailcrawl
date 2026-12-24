# Read Gmail through Executor

For offline use, [import an export](IMPORTING.md). Choose a live read only when you want to add recent messages. MailCrawl asks [Executor](https://executor.sh) to read Gmail and stores the result locally. It cannot change your mailbox.

> [!WARNING]
> **CLI 0.1.0** can retain fetched files after importing an owner copy. A conflict can also leave a message ID in the local ledger after `forget --yes`. Use offline imports for this version if you need reliable separation and cleanup. Version 0.2.0 fixes these cases for new operations. Upgrading alone does not repair earlier imports or guarantee erasure of old records.

## Before the first read

1. [Initialize the local account](IMPORTING.md#choose-an-account) with the matching address. Check the alias and the signed-in Gmail address in Executor. Using the wrong connection can mix accounts.
2. Use an Executor connection for Google's Gmail MCP server with only `gmail.readonly`. Confirm that the `executor` command works in the same environment. Executor keeps the Google credentials.
3. Set `EXECUTOR_ACCOUNT` to the linked account ID and `GMAIL_MCP_NAMESPACE` to the tool namespace shown by Executor, starting with `tools.`. These shell variables are placeholders for identifiers. Never paste OAuth tokens into commands or reports.

## Fetch recent messages

This example requests up to five message bodies in provider order and writes them to the local archive. Gmail MCP can return metadata for whole threads, including other messages. The five bodies may come from one conversation and may not be the five most recent messages.

```bash
mailcrawl --json fetch --account personal --executor-account "$EXECUTOR_ACCOUNT" --executor-namespace "$GMAIL_MCP_NAMESPACE" --max 5
```

The namespace selects Gmail MCP. The older REST route without a namespace is refused from 1 February 2027 UTC under [ADR 0003](adr/0003-gmail-agent-fetch-through-google-mcp.md).

## Incremental sync

MailCrawl 0.2.0 adds `sync`. Check `mailcrawl --help` first if you have an older version.

Choose a start at or before the last archived message. This first example covers 1 January 2026 UTC, from midnight inclusive to the next midnight exclusive. Replace both Unix timestamps with your own interval.

```bash
mailcrawl --json sync --account personal --executor-account "$EXECUTOR_ACCOUNT" --executor-namespace "$GMAIL_MCP_NAMESPACE" --since 1767225600 --until 1767312000
```

Check `ok`, `through` and `n_new`. To continue with the same connection, omit the start time. Use another bounded `--until` if there is a backlog. For an up-to-date archive, run the following command once per refresh.

```bash
mailcrawl --json sync --account personal --executor-account "$EXECUTOR_ACCOUNT" --executor-namespace "$GMAIL_MCP_NAMESPACE"
```

MailCrawl overlaps ten minutes and skips known IDs before asking for bodies. With no end time it stops 20 seconds short of now. It skips drafts, chats, spam and trash. It does not mirror later label changes or deletions. Scheduling and [Knowledge ingestion](AGENT-GUIDE.md#openclaw-knowledge) are separate choices.

If more than 500 messages are missing, shorten the interval. After a rate limit, wait for the provider to allow another request. A failed window leaves the checkpoint in place. Retry and check the returned `through` before moving on.

## Attachments and retention

MailCrawl asks for original MIME bytes first. In 0.2.0, when Gmail explicitly rejects RAW for a message with attachments or other non-body parts, MailCrawl retries with FULL_CONTENT. That record can contain body text and attachment metadata without attachment bytes or all original headers. A later owner export can supply the missing original. Keep your exports.

Derived model data from conversations containing fetched mail expires after 30 days. This does not automatically delete the fetched messages. See the [retention rules](SPEC.md#derived-data-retention).

## Disconnect and forget

Stop schedules first. Disconnect or revoke the app in Executor. MailCrawl cannot detect revocation. Check the local counts with `mailcrawl --json forget --account personal`. Opening the database can run migrations and purge expired data even during this preview. Verify the account and counts before adding `--yes` to apply it.

In 0.2.0, confirmation removes messages still marked as fetched, cleans their local references and clears the sync checkpoint. It preserves owner exports. If an earlier import kept a fetched file in place of the original, reimport the matching owner export with the corrected build. See the [replacement rules](SPEC.md#agent-fetch). A later sync needs an explicit start. Handle any separate Knowledge pages, agent records and backups according to their own retention policies.

Automatic [pre-migration snapshots](INSTALL.md#upgrade-or-roll-back) in `.mailcrawl-backups/` are separate copies. Review them when removing fetched mail. A restore can bring back a removed message or an earlier sync checkpoint.

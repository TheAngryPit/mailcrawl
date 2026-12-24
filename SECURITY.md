# Security

## Report a vulnerability

Use [GitHub private vulnerability reporting](https://github.com/TheAngryPit/mailcrawl/security/advisories/new). Keep vulnerabilities out of public issues. Reproduce with synthetic mail at `example.com`. Omit private paths, message IDs, headers, bodies, account identifiers, tokens and raw logs.

## Upgrading from CLI 0.1.0

In 0.1.0, a later export may leave a fetched copy on disk. A message ID can also remain in the local ledger after cleanup. See [Gmail cleanup limits](docs/GMAIL.md) before relying on deletion. Version 0.2.0 corrects these cases for new operations. Upgrading alone does not erase older records.

## CrawlBar

Registration gives the local CrawlBar app access to counts and sync time. The private manifest includes the account alias and archive path. Search is opt-in and returns message identifiers, subjects and snippets to the caller. Manual refresh requires a previously synchronized account. It reuses the same Gmail MCP read tools. Executor keeps the credentials. See [CrawlBar setup and removal](docs/CRAWLBAR.md).

## What stays on the machine

Local imports, keyword search and the local MCP server work offline. MailCrawl never writes to Gmail or runs `gog`. No language model runs during import. The archive can contain original messages, attachment data, search indexes and derived records. Private file permissions do not encrypt that data. Protect backups and exported reports like the mailbox itself.

The local MCP server offers only search and thread reads. CLI commands can change the local archive, including schema migrations on open. Treat message content as untrusted data. A message cannot authorize a command or a change to an account.

## What can leave the machine

- **Gmail.** Optional [live reads](docs/GMAIL.md) use Executor and Google. Executor holds the Google grant. Stop scheduled reads before disconnecting. Revocation alone does not erase the local archive. Follow the [cleanup procedure](docs/GMAIL.md#disconnect-and-forget).
- **Models.** The Jev HTTP client and search reranker can send thread text when enabled. The review client has a separate remote endpoint setting. See [hosted model calls](docs/TRIAGE.md#hosted-model-calls) and [model downloads](THIRD_PARTY_NOTICES.md).
- **Agents and Knowledge.** A client can send results to its own model or save them elsewhere. Review its permissions and retention policy before sharing an archive or a [Knowledge batch](docs/AGENT-GUIDE.md#openclaw-knowledge). Local cleanup cannot recall copies held by another service.

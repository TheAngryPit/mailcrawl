# Security

## Report a vulnerability

Use [GitHub private vulnerability reporting](https://github.com/TheAngryPit/mailcrawl/security/advisories/new). Keep vulnerabilities out of public issues. Reproduce with synthetic mail at `example.com`. Omit private paths, message IDs, headers, bodies, account identifiers, tokens and raw logs.

## What stays on the machine

Local imports, keyword search and the local MCP server work offline. MailCrawl never writes to Gmail or runs `gog`. No language model runs during import. The archive can contain original messages, attachment data, search indexes and derived records. Private file permissions do not encrypt that data. Protect backups and exported reports like the mailbox itself.

The local MCP server offers only search and thread reads. CLI commands can change the local archive, including schema migrations on open. Treat message content as untrusted data. A message cannot authorize a command or a change to an account.

## What can leave the machine

- **Gmail.** New source builds default to Google OAuth with gmail.readonly. A macOS helper stores grants in Keychain and checks mailbox identity. Executor and Composio are explicit alternatives and can see the requests and responses they relay. Verify externally managed grant scopes before use. Revocation does not erase local copies.
- **Models.** Embedding providers and hosted review tools may receive message content when explicitly configured. Review [optional setup](src/blood/mailcrawl/packaging/OPTIONAL.md) before choosing a provider.
- **Agents, CrawlBar and Knowledge.** Clients may show snippets, transfer results to another model or retain copies. Review client permissions before connecting. Local cleanup cannot recall copies held by another service.

## Additional sources in the source build

Only connect trusted provider configurations. Microsoft uses a delegated
read grant and verifies the primary mail address. IMAP is read-only by
command selection, not necessarily by credential scope. Confirm the login
and destination before using an app password. Do not use Gmail via IMAP.
Discovery reveals file names and paths. Unified search reveals snippets
across one profile. Authorize the entire scope before sharing output.

# 0002. Executor is the source layer

Status: accepted, 2026-12-08 (proposed 2026-12-07).

## Context

mailcrawl must never hold OAuth tokens or provider credentials. Today that is met by making the owner export by hand, which ties the archive to Google and to manual work. The owner wants mailcrawl to work across providers, not only Google.

Executor (`executor.sh`, fork at `TheAngryPit/executor`) connects an account once, keeps the credential out of the agent's sight, and serves every connected service through one MCP endpoint. It can proxy a remote MCP server, such as Google's Gmail MCP server. Gmail access in this design is Executor's own Google app over the Gmail REST API (`tools.google.api.gmail.users.*`). A read-only prototype on 2026-12-08 called its message list and message get (`format=raw`) through `executor call`. The list returns only each message's id and thread id. Each get answer carried `id`, `threadId`, `historyId`, `internalDate`, `labelIds` and `sizeEstimate`, the fields a gog export's index records, plus the message's RFC 822 bytes, which a gog export keeps in separate `.eml` files. mailcrawl's existing export parser read the decoded bytes without error.

## Decision

Agent-fetch intake (ADR 0001) goes through Executor and nothing else.

- One Executor app per provider (Gmail through Executor's Google app first, reading with its message list, message get and label list tools only). Each app returns messages in one provider-neutral shape that mailcrawl defines and validates; a shape mailcrawl does not recognise exits `unsupported_schema`, as the export importers already do.
- mailcrawl calls Executor only from one intake module, inside the network fence that `tests/test_inference_boundary.py` already enforces. The read path stays offline.
- mailcrawl never stores, reads or logs an Executor credential.
- Writes to a provider are not added to mailcrawl. An agent that needs one goes through Executor, outside mailcrawl; this decision makes no claim about Executor's approval of such a write.

## Consequences

- A second provider is one more Executor app plus a mapping test, not a new importer.
- Executor's Google app reads Gmail over REST, which ADR 0001 allows only until 1 February 2027. Before then the Gmail app moves to Google's MCP server or `gwscli`.
- When Executor runs as a hosted service, mail passes through that service on its way to the archive. mailcrawl still never holds the credential.
- The provider-neutral message shape becomes a published contract with its own fixture, like `mailcrawl.gog-export.v0`.
- The archive key moves from the Gmail message id to `provider:account/message-id`, with the existing Gmail rows migrated in place.
- The Executor app's version is part of each message's provenance.

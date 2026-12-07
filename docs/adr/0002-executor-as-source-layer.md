# 0002. Executor is the source layer

Status: proposed, 2026-12-07. Needs the owner's yes.

## Context

mailcrawl must never hold OAuth tokens or provider credentials. Today that is met by making the owner export by hand, which ties the archive to Google and to manual work. The owner wants mailcrawl to work across providers, not only Google.

Executor (`executor.sh`, fork at `TheAngryPit/executor`) connects an account once, keeps the credential out of the agent's sight, asks for approval on risky calls, and serves every connected service through one MCP endpoint. It can proxy a remote MCP server, such as Google's Gmail MCP server, and it runs locally.

## Decision

Agent-fetch intake (ADR 0001) goes through Executor and nothing else.

- One Executor app per provider (Gmail through Google's MCP server first). Each app returns messages in one provider-neutral shape that mailcrawl defines and validates; a shape mailcrawl does not recognise exits `unsupported_schema`, as the export importers already do.
- mailcrawl calls Executor only from one intake module, inside the network fence that `tests/test_inference_boundary.py` already enforces. The read path stays offline.
- mailcrawl never stores, reads or logs an Executor credential.
- Writes to a provider are not added to mailcrawl. An agent that needs one uses Executor's own approval flow.

## Consequences

- A second provider is one more Executor app plus a mapping test, not a new importer.
- The provider-neutral message shape becomes a published contract with its own fixture, like `mailcrawl.gog-export.v0`.
- The archive key moves from the Gmail message id to `provider:account/message-id`, with the existing Gmail rows migrated in place.
- The Executor app's version is part of each message's provenance.

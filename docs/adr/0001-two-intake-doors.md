# 0001. Two intake doors with their own rules

Status: proposed, 2026-12-07. Needs the owner's yes.

## Context

Until now mailcrawl had one way in: the owner exports mail (Takeout mbox or `gog backup export`) and imports the files. Google changed the rules for agents in November 2026. From 1 February 2027 the Workspace AI Tools Addendum requires AI agents and access tools to reach Workspace data through Google's MCP servers or `gwscli`, and its term 2(b) caps storage of derived "Google Technical Information" (vector embeddings, memory indexes, user profiles) at 30 days. Since 1 December 2026 the Gmail MCP server no longer returns raw MIME for messages with attachments.

So the same message can reach the archive under two different sets of rules, and the archive cannot treat them alike.

## Decision

mailcrawl has two intake doors, and every stored message records the door it first came through.

1. **Owner export.** Files the owner exported themselves. mailcrawl makes no API call. Raw MIME is kept and hashed. Derived data from these messages has no retention cap from the addendum.
2. **Agent fetch.** Messages an agent pulled through Executor (ADR 0002). For Google Workspace the source must be Google's MCP server or `gwscli`, never direct REST, from 1 February 2027, when the addendum applies. Until then, a dated exception (2026-12-08) allows Executor's Google app, which calls the Gmail REST API on mailcrawl's behalf; mailcrawl itself still calls no Google endpoint. Agent fetch moves to Google's MCP server or `gwscli` before that date. Today the Gmail MCP server returns no raw MIME for messages with attachments, which is why the move waits. Derived data built only from these messages is deleted after 30 days, and the deletion is enforced in code, not by a reminder. Provenance is the provider's message id plus a hash of the structured payload, because raw MIME is not always available.

A message seen through both doors keeps its owner-export provenance. Its derived data follows the stricter rule until an owner-export copy of it exists.

## Consequences

- The schema gains a door column on messages and a derived-data table that knows its source messages, so expiry can be computed.
- `embed`, `knn`, `jev` and `review` must read the door before they store anything.
- The owner-export door stays the main path for history. The agent-fetch door is for the recent tail between exports.
- Not legal advice. The addendum does not say whether a personal local archive is an access tool. This design assumes the stricter reading for the agent-fetch door.

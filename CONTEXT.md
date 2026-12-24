# mailcrawl context

mailcrawl keeps a person's mail on their own machine, in one SQLite archive per account that agents and people can search without touching the mail provider. Read this file before domain work. Decisions live in `docs/adr/`. The behavior contract is `docs/SPEC.md`. The ideal state and its criteria are `ISA.md`.

## Layers

```
Provider (Gmail)
  -> Intake doors (owner export, agent fetch through Executor)
  -> Core archive (provider-neutral SQLite, provenance per message)
  -> Read surface (JSON CLI, read-only MCP)
  -> Consumers (OpenClaw Knowledge scribe, LifeOS, Almanac)
```

| Layer | What it owns | What it never does |
|---|---|---|
| Providers | The mail itself | n/a: mailcrawl does not talk to them directly |
| Intake doors | Getting messages in, and recording which door each one came through | Hold credentials, write to the provider |
| Core archive | Messages, threads, labels, cleaned text, provenance, decisions | Network calls on the read path, a language model on the crawl path |
| Read surface | Search and thread reads for agents and people | Provider writes or MCP mutations |
| Consumers | Turning mail into knowledge, tasks, pages | Live inside this repository |

Writes to a provider (labels, archive, send) are not mailcrawl's job. They belong to the agent stack, through Executor and the provider's own approval flow.

## CrawlBar

The installed CLI registers the selected local archive using CrawlBar’s external app protocol. Only `crawlbar_install.py` invokes the CrawlBar CLI. Status and optional keyword search read SQLite without migrations. Manual refresh uses the existing incremental Gmail reader and its connection check. [Setup](docs/CRAWLBAR.md) and [contract](docs/SPEC.md#crawlbar-control-protocol-021).

## Intake doors

There are two doors, and the rules differ by door. See `docs/adr/0001-two-intake-doors.md`.

- **Owner export.** The owner exports their own mail (Google Takeout mbox, `gog backup export`, later Outlook PST or IMAP dumps) and points mailcrawl at the file. No API access happens inside mailcrawl. The Takeout importer computes a SHA-256 fingerprint of the [normalized message bytes](docs/SPEC.md#41-takeout-mbox-import), excluding the mbox framing.
- **Agent fetch.** Executor holds the Google account. The candidate's `sync` and namespaced `fetch` use Gmail MCP. The legacy REST option for `fetch` ends on 1 February 2027 UTC. A structured record can lack original headers and attachment bytes until an owner export supplies them. The owner must run `forget` after disconnecting. See the [connection and cleanup guide](docs/GMAIL.md) and [retention contract](docs/SPEC.md#derived-data-retention).

## Google Workspace terms (checked 2026-12-07)

From Google's own pages, read on 2026-12-07:

- 11 Nov 2026: Workspace MCP servers refuse OAuth clients not marked "Use this client for an AI-powered agent".
- 24 Nov 2026: the Gmail MCP server is generally available. `gwscli` is the official Workspace CLI.
- 1 Dec 2026: the Gmail MCP server no longer returns the RAW message format for messages with attachments or non-body parts.
- 1 Feb 2027: the Workspace AI Tools Addendum takes effect. AI agents and access tools reach Workspace data through MCP or `gwscli`; direct REST calls by external agents are held to Standard Tier quotas.
- The addendum's term 2(b) forbids storing "Google Technical Information" for more than 30 days, and that definition names vector embeddings, memory indexes and user profiles.
- 1 Apr 2027: Scaled Tier billing starts.

Sources: `developers.google.com/workspace/release-notes`, `developers.google.com/workspace/gmail/release-notes`, `workspace.google.com/terms/ai-tools`, `developers.google.com/workspace/guides/quota-usage-tiers`, `developers.google.com/workspace/guides/workspace-cli`.

Whether a personal, local archive with no model on the fetch path counts as an access tool is not settled by the text. mailcrawl is designed as if it does for the agent-fetch door. This is a design choice, not legal advice.

## What is proven

- Agent fetch is held by `tests/test_agent_fetch.py` against a stand-in `executor`: every row `agent-fetch`, every thread stamped to expire, the original bytes kept, and a second fetch adds nothing.
- Fetch through Google's Gmail MCP server is held by `tests/test_gmail_mcp.py` against a stand-in shaped like Google's published tool reference (read 2026-12-09): only the four read tools under the given namespace, raw bytes for a body-only message, a structured record otherwise, a later Takeout replacing the record, and `forget` removing only agent-fetch mail. These tests make no live requests.
- The 2026-12-09 Python 3.15 run reported 437 tests with 24 skipped without sqlite-vec. For the current checks see [Contributing](CONTRIBUTING.md).
- A real Takeout of 2,055 messages (1,275 threads, 49 labels) imported with 0 errors on 2026-10-11. A second import added 0 messages. A `gog` export over it reconciled 1,634 messages and added 4. No Gmail writes. The run record stays on the owner's machine.
- Every stored message records its intake door (schema v12). A v11 archive built by the previous code migrated in place on 2026-12-07: all rows became `owner-export`, and an empty or unknown door was refused even from the raw `sqlite3` shell. Synthetic fixtures only.
- Every message has an archive key, `provider:account/message-id` (schema v13). On 2026-12-08 a v12 archive with 8 messages, built by the code at `main` (`30c5a1f`), migrated in place: 8 of 8 keys became `gmail:personal/<id>`, `search --json` returned the key, a reimport added 0, and an empty, malformed or duplicate key was refused from the raw `sqlite3` shell. Synthetic fixtures only.
- `threads --changed-since` lists threads the archive changed, oldest change first (schema v14). On 2026-12-08 a v13 archive with 3 threads, built by the code at `32fbe3d`, migrated in place with change numbers 1 to 3. A reimport then listed nothing, and a gog import listed its 3 touched threads as changes 4 to 6. Synthetic fixtures only.
- Derived model answers from agent-fetch mail expire 30 days after arrival (schema v15). On 2026-12-08 a v14 archive built by the code at `811a0c1`, with an agent-fetch thread planted 31 days old and one 29 days old, was opened by `stats`: the old thread lost its `jev_answers` and `jev_rerank` rows, the young one and the owner-export threads kept theirs, and the stamp matched arrival × 1000 + 30 days exactly. Synthetic fixtures only. Vectors are not covered yet.
- The [multi-year import](README.md#status) is separate from ongoing sync. Gmail remains the only supported provider. The [local MCP server](docs/AGENT-GUIDE.md) exposes two read tools.
- `tests/test_incremental.py` covers the candidate’s sync windows, replay and failure handling. A passing fixture run cannot establish coverage for a particular mailbox.

## Words

- **Archive**: the local SQLite database for one account.
- **Door**: the path a message took into the archive. Every message has exactly one door: the one it first came through, until an owner export of the same message moves it to `owner-export` (ADR 0003).
- **Derived data**: anything computed from messages, such as embeddings, kNN neighbours, Jev answers and review decisions.
- **Consumer**: a program outside this repository that reads the archive through the read surface.

# mailcrawl context

mailcrawl keeps a person's mail on their own machine, in one SQLite archive that agents and people can search without touching the mail provider. Read this file before domain work. Decisions live in `docs/adr/`. The behavior contract is `docs/SPEC.md`. The ideal state and its criteria are `ISA.md`.

## Layers

```
Providers (Gmail, Outlook, IMAP, ...)
  -> Intake doors (owner export, agent fetch through Executor)
  -> Core archive (provider-neutral SQLite, provenance per message)
  -> Read surface (JSON CLI today, read-only MCP later)
  -> Consumers (OpenClaw Knowledge scribe, LifeOS, Almanac)
```

| Layer | What it owns | What it never does |
|---|---|---|
| Providers | The mail itself | n/a: mailcrawl does not talk to them directly |
| Intake doors | Getting messages in, and recording which door each one came through | Hold credentials, write to the provider |
| Core archive | Messages, threads, labels, cleaned text, provenance, decisions | Network calls on the read path, a language model on the crawl path |
| Read surface | Search and thread reads for agents and people | Writes to the archive or the provider |
| Consumers | Turning mail into knowledge, tasks, pages | Live inside this repository |

Writes to a provider (labels, archive, send) are not mailcrawl's job. They belong to the agent stack, through Executor and the provider's own approval flow.

## Intake doors

There are two doors, and the rules differ by door. See `docs/adr/0001-two-intake-doors.md`.

- **Owner export.** The owner exports their own mail (Google Takeout mbox, `gog backup export`, later Outlook PST or IMAP dumps) and points mailcrawl at the file. No API access happens inside mailcrawl. The Takeout importer computes a SHA-256 fingerprint of the [normalized message bytes](docs/SPEC.md#41-takeout-mbox-import), excluding the mbox framing.
- **Agent fetch.** An agent pulls mail through Executor, which holds the account and the approvals (`docs/adr/0002-executor-as-source-layer.md`). For Google Workspace this must go through Google's Workspace MCP servers or `gwscli`, and Google's AI Tools Addendum applies: derived data such as embeddings and memory indexes may not be kept more than 30 days.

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

- 399 unit tests pass on Python 3.15 (run 2026-12-08: 24 skipped without sqlite-vec, none with sqlite-vec and pillow installed).
- Agent fetch works on a real account. On 2026-12-08 `fetch` read the 10 newest messages of one of the owner's work accounts through the cloud Executor's Google app, read-only, into a scratch archive: 10 new, 0 errors, every row `agent-fetch`, every thread stamped to expire, raw bytes 0600. A second fetch added 0 and found 10 duplicates. The archive stays on the owner's machine.
- A real Takeout of 2,055 messages (1,275 threads, 49 labels) imported with 0 errors on 2026-10-11. A second import added 0 messages. A `gog` export over it reconciled 1,634 messages and added 4. No Gmail writes. The run record stays on the owner's machine.
- Every stored message records its intake door (schema v12). A v11 archive built by the previous code migrated in place on 2026-12-07: all rows became `owner-export`, and an empty or unknown door was refused even from the raw `sqlite3` shell. Synthetic fixtures only.
- Every message has an archive key, `provider:account/message-id` (schema v13). On 2026-12-08 a v12 archive with 8 messages, built by the code at `main` (`30c5a1f`), migrated in place: 8 of 8 keys became `gmail:personal/<id>`, `search --json` returned the key, a reimport added 0, and an empty, malformed or duplicate key was refused from the raw `sqlite3` shell. Synthetic fixtures only.
- `threads --changed-since` lists threads the archive changed, oldest change first (schema v14). On 2026-12-08 a v13 archive with 3 threads, built by the code at `32fbe3d`, migrated in place with change numbers 1 to 3. A reimport then listed nothing, and a gog import listed its 3 touched threads as changes 4 to 6. Synthetic fixtures only.
- Derived model answers from agent-fetch mail expire 30 days after arrival (schema v15). On 2026-12-08 a v14 archive built by the code at `811a0c1`, with an agent-fetch thread planted 31 days old and one 29 days old, was opened by `stats`: the old thread lost its `jev_answers` and `jev_rerank` rows, the young one and the owner-export threads kept theirs, and the stamp matched arrival × 1000 + 30 days exactly. Synthetic fixtures only. Vectors are not covered yet.
- No full multi-year mailbox, no second provider and no MCP read surface exist yet.

## Words

- **Archive**: the local SQLite database for one account.
- **Door**: the path a message took into the archive. Every message has exactly one first door.
- **Derived data**: anything computed from messages, such as embeddings, kNN neighbours, Jev answers and review decisions.
- **Consumer**: a program outside this repository that reads the archive through the read surface.

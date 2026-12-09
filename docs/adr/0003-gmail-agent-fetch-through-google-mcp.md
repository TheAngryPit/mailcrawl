# 0003. Gmail agent fetch through Google's Gmail MCP server

Status: accepted, 2026-12-09 (owner: "Yes, build it").

## Context

ADR 0001 lets agent fetch read Gmail through Executor's Google app, which calls the Gmail REST API, only until 1 February 2027. From that date the Workspace AI Tools Addendum (last modified 24 November 2026, read 2026-12-09) term 1 requires a tool driven by an AI agent to use a "Google MCP", which the addendum defines as a Google MCP server "or tool interface (such as Google Workspace CLI)".

What Google's Gmail MCP server returns, from its tool reference (last updated 2026-12-02, read 2026-12-09):

- `get_message` takes `messageFormat`: `MINIMAL`, `METADATA_ONLY`, `PLAIN_TEXT` (default), `FULL_CONTENT` or `RAW`.
- `RAW` returns the original MIME only for body-only messages (`text/plain`, `text/html`, `multipart/alternative`). A message with attachments, inline images, a calendar invite, a complex multipart body or a large remote-stored body returns `INVALID_ARGUMENT`.
- `FULL_CONTENT` returns `threadId`, `internalDate`, `historyId`, `labelIds`, `sizeEstimate`, sender and recipient addresses with display names, subject, `date`, `plaintextBody`, `htmlBody`, and attachment metadata (`id`, `mimeType`, `filename`, `partId`). It returns no other header: no `Message-ID`, `In-Reply-To` or `Reply-To`.
- No Gmail MCP tool returns attachment bytes. The official `gwscli` exposes the same Gmail tools (it needs `gmailmcp.googleapis.com` enabled), so it has the same limits.

Most real mail carries an attachment or an inline image, often only a signature logo, so `RAW` alone would miss most of the recent tail.

The addendum also says (term 2(d)) that user data obtained through an access tool is not kept after that tool is disconnected or its access revoked. Messages themselves are user data, not "Google Technical Information", so the 30-day cap of term 2(b) stays on derived data only, as ADR 0001 has it.

## Decision

1. **Path.** Gmail agent fetch reads through Google's Gmail MCP server, connected as an Executor app (ADR 0002 stays: Executor holds the account, mailcrawl calls only Executor). The OAuth client behind it is marked "Use this client for an AI-powered agent". If Executor cannot proxy that server, `gwscli` run as a child process is the fallback, with its own credential store, and a new decision records it.
2. **Tools.** Only `search_threads` (or the list tool the server offers), `get_thread`, `get_message` and `list_labels`. Nothing that writes. `get_thread` is there because a search shows at most five messages per thread (added while building, 2026-12-09).
3. **Raw when Google gives it.** mailcrawl asks for `RAW` first. When the answer is `INVALID_ARGUMENT`, it asks for `FULL_CONTENT` for that message and stores a structured record: the fields above, the body text from `plaintextBody` or `htmlBody` through the same text rule as an export, and attachment metadata without bytes. The row records which form it holds, so nothing reads a structured record as original MIME, and its archive key and door are as for any agent-fetch row.
4. **A later export completes the row.** When an owner export later carries the same message, the export's original bytes replace the structured record, and the row's door becomes `owner-export` as ADR 0001 already provides.
5. **Revocation forgets.** A `mailcrawl` command deletes every agent-fetch message of an account that has no owner-export copy, with its raw files, search rows and derived data, and the owner runs it when they disconnect or revoke the Gmail app. mailcrawl cannot see a revocation, so the command is the owner's step, named in the SPEC and the README.
6. **The REST app goes on the date.** By 1 February 2027 `mailcrawl fetch` for Gmail calls no `tools.google.api.gmail.*` tool, and a test fails if one is reachable.

## Consequences

- A new published shape, `mailcrawl.gmail-mcp.v0`, with a synthetic fixture built from Google's documented output, held like the gog export shape; an unknown answer exits `unsupported_schema`.
- Agent-fetch rows can lack original bytes. Search, `thread` and the text rule work from the stored body; attachment text (PDF and the like) and `Reply-To` bot marking are missing for those rows until an export arrives. `thread` threads them by `threadId`, and `reply_to_message_id` is empty for them.
- The fetch needs a Google Cloud project with `gmail.googleapis.com` and `gmailmcp.googleapis.com` enabled, set up by the owner. Requests count toward that project's usage tier.
- Not legal advice. Whether the addendum covers a personal archive at all is still the open question in ADR 0001; this design follows the strict reading.

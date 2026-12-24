---
phase: complete
progress: 46/46
name: "mailcrawl"
task: "Own every inbox locally, readable by any agent"
slug: 20261207-mailcrawl
started: 2026-12-07T23:30:00Z
updated: 2026-12-24T09:05:50Z
next_action: "Review the local archive upgrade changes before distributing a new version."
---

# mailcrawl

## Ideal State

### L3 · One sentence

Every inbox the owner has, from any provider and every year, lives in one private archive on their own machine, and any of their agents can read it instantly and safely, so mail becomes knowledge without ever handing the mailbox to someone else.

### L2 · Summary

The owner's whole mail history is theirs, local and searchable, and agents learn from it under rules that stay ahead of the providers.

- **Every provider, every year.** Gmail first, then Outlook and IMAP, through owner exports for history and Executor for the recent tail, in one provider-neutral archive.
- **Private by construction.** No credentials, no provider writes, no network on the read path, and each message knows which door it came through and which rules follow from that.
- **Agents read it like a library.** A read-only surface (CLI now, MCP next) lets OpenClaw's Knowledge scribe, LifeOS and Almanac learn from mail without touching the mailbox.
- **Ahead of the rules.** Google's agent terms from 1 February 2027, and whatever other providers bring next, are met by design: retention, doors and provenance are enforced in code.

### L1 · Full articulation

Today the owner's mail is spread across several Gmail accounts, and every agent that wants to know something from it has to open the mailbox itself, with its own credentials, its own copy and its own rules. Google has just made that worse for agents: from 1 February 2027 they must go through Google's MCP servers or `gwscli`, derived data such as embeddings is capped at 30 days, and raw MIME is no longer guaranteed.

mailcrawl is the answer to that. The owner's history comes in once, from their own exports, with the original bytes kept and hashed. The recent tail comes in through Executor, which holds the account and the approvals, so mailcrawl never touches a credential. Every message carries its door, and the rules that follow from the door are enforced by code: what may be embedded, for how long, and what must be deleted.

On top sits one read surface. An agent asks for threads changed since a time, or reads one thread, and gets the same normalized shape that OpenClaw's Knowledge source-ingest already understands. The Knowledge scribe then does what it does well: triage, decisions, commitments, people. mailcrawl stays the library and never becomes the librarian.

The owner never has to think about which account, which provider or which policy. They see one archive, they know nothing left the machine without their say, and their agents simply know what was said in their mail.

## Problem

- Mail lives in the providers. Each agent that needs it opens the mailbox with its own credentials and makes its own copy.
- mailcrawl is tied to Google exports and to manual imports, and its key is the Gmail message id.
- Google's Workspace AI Tools Addendum (effective 1 February 2027) changes how agents may reach and keep Gmail data. The archive does not yet know how a message arrived, so it cannot apply the right rule.
- Nothing reads the archive yet: the MCP is a later phase and no consumer is connected.

## Vision

The owner asks an agent "what did I promise the town hall in October?" and gets the answer with the thread cited, in seconds, while the mailbox was never opened and nothing left the machine.

## Out of Scope

- Writing to any mail provider: labels, archiving, sending, deleting. That belongs to the agent stack through Executor approvals.
- Turning mail into knowledge pages. That is the OpenClaw Knowledge scribe's job.
- A hosted or multi-user service.

## Principles

- The archive is the owner's. Nothing leaves the machine without explicit config.
- Fail closed: an unknown shape is refused, never guessed.
- Derived data follows the strictest rule of its source messages.

## Constraints

- No credentials in mailcrawl, ever (ADR 0002).
- mailcrawl never calls a Google REST endpoint itself. Agent fetch for Google Workspace reads through Executor's Google app until 1 February 2027 and through Google's MCP server or `gwscli` from then on (ADR 0001, ISC-25).
- Python stays the language until the archive contract settles; the planned Go port comes after.

## Features

### F0 · Cross-cutting

Why: the privacy floor that makes the archive safe to own.

- [x] ISC-1: Anti: no code path writes to any mail provider
- [x] ISC-2: Anti: no model call runs outside a declared inference point
- [x] ISC-3: Archive database files are created with mode 0600
- [x] ISC-4: An unverified export layout exits with error `unsupported_schema`
- [x] ISC-5: Anti: no provider or Executor credential appears in the archive (R20, `tests/test_no_credentials.py`, which fails when a failed call's output reaches a message; live 2026-12-09: the owner's real archive after its first 1,583 messages held 0 matches for 7 credential patterns, OAuth access and refresh tokens, Bearer values, client secrets, Executor keys and account ids)

### F1 · Owner-export intake

Why: the owner's full history comes in from their own exports, with original bytes.

Reach: `mailcrawl import mbox` and `mailcrawl import gog-export`.

- [x] ISC-6: A real 2,055-message Takeout imports with zero errors
- [x] ISC-7: A second import of the same Takeout adds zero messages
- [x] ISC-8: One full multi-year Gmail account imports with zero errors (2026-12-10, mailcrawl at 1bbf86d: a gog export of a real Gmail account, 105,568 messages from 2017 to 2026, 19 GB, imported with `--max-import-mib 65536`: n_error 0, n_new 103,972, n_dup 1,583 from an earlier 1,583-message gog export, n_refused 13, all by the fixed per-message limits (12 `image_limit`, 1 `input_limit`, from the ledger); a second import gave n_new 0, n_dup 105,555, n_error 0. A 16,384 budget ran out of extracted text and rolled back with the archive unchanged)
- [x] ISC-9: README status matches what the archive has proven (README Status names the 105,568-message import, its 13 refusals and the idempotent reimport, matching ISC-8)
- [x] ISC-35: A friend importing a large mailbox succeeds on the first try without knowing `--max-import-mib` (`import mbox` and `import gog-export` size the four budgets from the export on disk, four times its size from 512 up to 65536, report the budget as `max_import_mib`, and let the flag win; `tests/test_import_limits.py` `BudgetFromExportTest`: a 520 MiB mbox of two messages and a sparse tail imports one new and refuses the oversized one where it exited 2 `mbox import byte limit exceeded` on f0ae1c3, in about a second with no data written, a small mbox reports 512, a gog export with a 19,000,000,000-byte sparse file beside it reports 65536 and `--max-import-mib 2048` reports 2048; the measured case, 19 GB, failed at 16,384 and passed at 65,536, so four times lands on the maximum; live 2026-12-10 on that same real gog export into a fresh archive with no flag: `max_import_mib` 65536, n_seen 105,568, n_new 105,555, n_error 0, n_refused 13, in 929 s)

### F2 · Intake doors

Why: each message knows how it arrived, so the right rules apply (ADR 0001).

- [x] ISC-10: Every stored message has a non-null intake door
- [x] ISC-11: Existing Gmail rows migrate to door `owner-export` in place
- [x] ISC-12: Archive key is `provider:account/message-id` for new rows

### F3 · Agent fetch through Executor

Why: the recent tail arrives without manual exports and without credentials (ADR 0002).

Reach: a `mailcrawl fetch` command that calls one Executor app.

- [x] ISC-25: From 1 February 2027, Workspace agent fetch reads through Google's MCP server or `gwscli`, never REST (ADR 0003). R18 and `tests/test_gmail_mcp.py` cover the REST cutoff. A live MailCrawl fetch through Executor and Google's Gmail MCP server passed on 2026-12-23.
- [x] ISC-26: A Gmail MCP message without raw MIME is stored as a structured record that nothing reads as original bytes (ADR 0003)
- [x] ISC-27: A later owner export of the same message replaces its structured record with the original bytes
- [x] ISC-28: One command deletes every agent-fetch message of an account that has no owner-export copy, with its raw files, search rows and derived data (Addendum term 2(d)); an image file that an exported message or another archive in the home names, in any spelling of its path, stays (`tests/test_gmail_mcp.py`: the same image named through a symlinked home failed on f0ae1c3 and stays now; #93)
- [x] ISC-37: A thread `forget` shrinks is listed by `threads --changed-since` with its new `msg_count`; a thread it empties is deleted, so no table of the archive holds its Gmail thread id or the id of a forgotten message, and `threads`, `thread`, search and `stats` no longer know it (`tests/test_gmail_mcp.py`; the shrunk thread was missing from the listing on f0ae1c3, and 5aec623 kept the emptied thread's id in a row with no messages; #92)
- [x] ISC-38: After `forget`, no ledger row holds the id of a message it forgot: the rows that did are rewritten without the id and chained again, one `forget` row records the counts and no id, and the ledger still refuses every other update and delete; and no word of a forgotten message stays in any table, the full-text index tables included, or in the archive file (`tests/test_gmail_mcp.py`; the id stayed in the ledger on f0ae1c3, and a word of the message stayed in the index tables at f1be66b; #95)
- [x] ISC-34: An owner-export row never holds bytes an agent fetched: an export whose bytes differ from a fetched `mime` copy replaces it, the fetched raw file is deleted, and a later fetch never brings it back nor counts it as an error, while a file a row still names is never deleted, however the home path is spelled (`tests/test_export_bytes_win.py`; a refetch through a symlinked or relative home deleted the named file on 4647e8c, found in review round 2, and keeps it after the fix; the two refetch cases failed on bed27fd after the review found them, a restored file after a Takeout and `n_error` 1 on every fetch after a gog export; failed on `main` at 03794e6 for both doors, a Takeout kept the fetched bytes and a gog export counted `n_error` 1 and left the row on `agent-fetch`, and passes after the fix, with `make check` green at bed27fd; #96)
- [x] ISC-36: No owner-export row names a file in the fetch directory, and importing the owner's export again converges an archive that does: other bytes replace the fetched copy, the same bytes repoint the row, the fetched file is deleted when no row names it, `forget` keeps the owner copy, a second import changes nothing, and a daily fetch afterwards leaves no fetched file behind in either order (`tests/test_owner_export_claim.py`; review found the daily fetch after a same-bytes gog export restoring an unnamed file, failed then fixed by queueing every fetched file for the same-file check; before #104 a Takeout over a fetched message claimed the row and kept the fetched bytes, and a gog export of the same bytes left the row naming the fetched file; the repair cases failed on f0ae1c3, a gog export with other bytes counted `n_error` 1 on a pre-fix row and a Takeout skipped it as already stored)
- [x] ISC-32: Any account alias that is safe as a file name works, so the owner names their own accounts; a name that could escape the archive directory or the archive key is refused (`tests/test_account_alias.py`: `Work-2` initializes, imports and lists as `gmail:work-2/…`; seven unsafe names exit 2 before a file is written; a v17 archive keeps its rows and migrates, also under two concurrent opens; two of the four fail on `main`, 2026-12-09)
- [x] ISC-13: Gmail Executor app returns messages in the published neutral shape (`tests/test_agent_fetch.py`)
- [x] ISC-14: An unrecognised Executor payload exits with `unsupported_schema` (`tests/test_agent_fetch.py`)
- [x] ISC-15: Anti: agent fetch never calls a Google REST endpoint directly (`agentfetch.py` holds no network module, R16; a planted `urllib` import fails `tests/test_inference_boundary.py`)
- [x] ISC-16: Intake module is the only module that reaches Executor (`tests/test_agent_fetch.py`; a planted tool path in another module fails it)

### F4 · Derived-data retention

Why: embeddings and decisions respect the terms of the door their messages came through.

- [x] ISC-17: Derived rows from agent-fetch messages expire after 30 days (Jev tables at ef5c1ab, vectors on `feat/retention-vectors`; `tests/test_retention.py`)
- [x] ISC-18: Derived rows from owner-export messages carry no expiry, also when the export claims a message an agent fetched (`tests/test_retention.py`, live v14 → v15 run 2026-12-08; `tests/test_owner_export_claim.py`: a Takeout and a gog export, with other bytes or the same, each leave the thread unstamped and its derived rows through a purge 400 days on, and a thread that still holds another fetched message keeps that one's stamp; the claim kept the agent-fetch stamp on f0ae1c3, three of the four cases failed there, and the import now recomputes it; #94)
- [x] ISC-19: Anti: an expired derived row is still readable after expiry (Jev tables held at a16299e: purge on open, the read-only review hides them, writers store nothing; vectors purged when `require_vec` opens them and never stored for an expired thread)

### F5 · Read surface

Why: agents read the archive without touching the mailbox.

Reach: `mailcrawl threads --changed-since` and `mailcrawl thread --id`, then a read-only MCP.

- [x] ISC-20: Thread read output validates against Knowledge `gmail-normalize` message shape (`tests/test_thread_read.py` matches the upstream script's own rows at openclaw `4db56b1`; live 2026-12-08: an imported fixture thread fed Knowledge's `chat-transcript.mjs` and `source-manifest.mjs snapshot` with exit 0; an archive stored by the older HTML converter is re-derived by a gog reimport, `tests/test_ingest.py`, and by a Takeout reimport, `tests/test_text_rule.py`)
- [x] ISC-21: Changed-since listing returns threads oldest change first (commit 6749609; `tests/test_changed_since.py`, live v13 → v14 run 2026-12-08)
- [x] ISC-22: Read-only MCP exposes search and thread read only (`tests/test_read_mcp.py`; live 2026-12-08: `mailcrawl mcp` over a pipe listed `search, thread`, refused `decide` with -32602, archive sha256 unchanged; a writer's open WAL is left byte for byte unchanged, a test that fails when the reader checkpoints)

### F6 · Knowledge scribe source

Why: OpenClaw's Learn from Mail scribe learns from the local archive instead of Composio.

- [x] ISC-23: A mailcrawl reader script feeds `source-manifest.mjs snapshot` without errors (`scripts/knowledge/mailcrawl-read.mjs` over `thread --format gmail`; `tests/test_knowledge_reader.py` runs it with Knowledge's own `gmail-normalize.mjs` and `source-manifest.mjs` at `4db56b1` and holds their rows to `mailcrawl thread`, and fails when labels are dropped; live 2026-12-09 on 48 real threads of the owner's personal account: check, list and threads exit 0, triage read all 48, normalized rows byte-identical to `mailcrawl thread` for 48 of 48, 48 snapshots with exit 0)
- [x] ISC-24: A scribe run on ten selected threads records pages and checkpoints.

### F7 · Distribution

Why: a friend installs mailcrawl from the README, and any agent finds it on ClawHub like the other crawlers' skills.

- [x] ISC-29: A wheel install gives a `mailcrawl` command, and every command in the README quickstart runs from it in a fresh venv outside the checkout (`[project.scripts]` adds the command; `scripts/wheel-install.sh`, which CI runs, fails unless the venv's own `mailcrawl` is first on `PATH` and then runs the README quick start from the checkout under a throwaway `HOME`; it failed on `main`'s `pyproject.toml` with "the wheel did not install a mailcrawl command" and passes on this branch, 2026-12-09)
- [x] ISC-30: The mailcrawl skill (`.agents/skills/mailcrawl/`) names only commands and flags the installed CLI accepts, and its read commands run on the synthetic fixture (`tests/test_doc_commands.py` parses every `mailcrawl` line in the README and skill fences with the CLI's own parser, and failed on two real mistakes before it passed: `search --since` took a date where the CLI takes unix seconds, and a `<thread id>` placeholder; live on the synthetic fixture: `stats` on an uninitialized alias gives `usage`, `search` hits, `threads` pages 2, 1, 0 with `next` 2, 3, 3)
- [x] ISC-31: `clawhub publish --dry-run` accepts the skill folder, and the README follows the OpenClaw README standard: its relative links resolve and its badges render (`clawhub publish .agents/skills/mailcrawl --dry-run` as TheAngryPit printed `Would publish mailcrawl@0.1.0`, and the slug is free; README to the OpenClaw README standard with long reference sections moved verbatim to `docs/IMPORTING.md` and `docs/TRIAGE.md`; every relative link resolves and the three badges render (shields 200, no invalid card), 2026-12-09; published as `mailcrawl` 0.1.0 on 2026-12-10, moderation CLEAN. ClawHub licenses every skill MIT-0, so the skill folder carries an MIT-0 `LICENSE` and both READMEs say the command stays MIT; `make check` passes and the dry run would publish 4 files, 2026-12-10. The README installs with `brew install theangrypit/tap/mailcrawl` first, as the standard puts the smallest path first, with a fourth badge for the tap (shields 200), and the skill names the same command, 2026-12-10)
- [x] ISC-33: A version tag, and only one matching `mailcrawl/version.py`, publishes an immutable GitHub release whose files carry a build attestation `gh attestation verify` accepts, and `brew install theangrypit/tap/mailcrawl` installs that exact file (`release.yml`; `scripts/release-tag.sh` refuses `v0.2.0` against 0.1.0; the wheel gate runs in a separate job without the attestation token; the build tools install only by the sha256 in `scripts/release-requirements.txt`, and a no-isolation build from them produced the sdist and wheel locally on 2026-12-09; the formula from that sdist installed, passed `brew test` and `brew audit --strict`, and a changed sha256 was refused. On 2026-12-10 the tag `v0.1.0` at f535723 ran release run 48432542216 with both jobs green; GitHub reports the release `immutable: true`; `gh attestation verify` with the signer workflow, source ref and no self-hosted runners accepts the sdist and the wheel, and both match SHA256SUMS; tap PR TheAngryPit/homebrew-tap#1 passed `tap tests` on GitHub and merged, and `brew install theangrypit/tap/mailcrawl` from the public tap installed 0.1.0, ran `init` for a new alias, and passed `brew test`)

### F8 · Incremental archive and beta candidate

- [x] ISC-39: A Gmail MCP sync adds missing messages to the main archive, excludes drafts, trash, spam and chats, keeps owner exports intact, and resumes without advancing past an incomplete interval.
- [x] ISC-40: A clean local 0.2.0 build installs, reads a 0.1.0 archive, runs the incremental command with synthetic Gmail MCP and preserves the documented search flow.

### F9 · Release preparation

- [x] ISC-41: The two exact distributions pass the README example outside the checkout, reject a wrong result and clean up missing input. The workflow is configured to pass the same files to the release job.
- [x] ISC-42: A candidate Homebrew formula pins the local source digest and tests an import, a search hit and a duplicate. The tap keeps its public provenance check.
- [x] ISC-43: A versioned ClawHub dry run accepts the reviewed skill. The skill scopes searches to the requested local account. A local search prompt selects the skill and a send-and-archive prompt does not.

### F10 · CrawlBar

- [x] ISC-44: An installed MailCrawl registers one selected archive in CrawlBar. Status and doctor expose aggregate counts and the last confirmed sync without opening Gmail. Search is opt-in and read-only.
- [x] ISC-45: Opt-in manual refresh resumes a previously bound Gmail MCP sync. It cannot change connections or write to Gmail. Existing registrations remain intact.
- [x] ISC-46: The installed CLI upgrades an older archive once on first writable open, validates it before commit and can recover a verified copy without replacing live data. Homebrew follows the same path.

## Not yet specified

- fog: does the AI Tools Addendum treat a personal local archive as a GWS access tool — needs the owner's call or legal advice
- fog: what Microsoft and other providers require of agents reading mail — needs a provider survey before the second provider
- fog: whether the reader for the scribe is also offered upstream to OpenClaw — the owner's call after ISC-24 (it ships in this repository for now, see Decisions)

## Test Strategy

| isc | type | check | threshold | tool |
|---|---|---|---|---|
| ISC-1 | bash | network and process imports refused outside owners | pass | `python3 -m unittest tests.test_inference_boundary` |
| ISC-2 | bash | model calls only at declared points | pass | `python3 -m unittest tests.test_inference_boundary tests.test_zz_no_model_import` |
| ISC-3 | bash | new archive and sidecars are private | pass | `python3 -m unittest tests.test_private_files` |
| ISC-4 | bash | unknown layout refused | pass | `python3 -m unittest tests.test_cli tests.test_gog_native` |
| ISC-6 | manual | real Takeout import errors | 0 | owner's run record, 2026-10-11 |
| ISC-7 | manual | second import new messages | 0 | owner's run record, 2026-10-11 |
| ISC-10 | bash | empty, blank or unknown door refused on insert and update; both importers write `owner-export` | pass | `python3 -m unittest tests.test_intake_door` |
| ISC-11 | bash | a v11 archive with rows migrates to v12, every row `owner-export`, also when two commands open it at once | pass | `python3 -m unittest tests.test_intake_door.IntakeDoorTest.test_v11_archive_rows_migrate_to_owner_export tests.test_intake_door.IntakeDoorTest.test_two_commands_opening_a_v11_archive_together_both_succeed` |
| ISC-12 | bash | imports give every row `gmail:<alias>/<id>`, search returns it, a v12 archive gains keys in place, and an empty, malformed or duplicate key is refused | pass | `python3 -m unittest tests.test_archive_key` |
| ISC-21 | bash | `threads --changed-since` lists every changed thread once, oldest change first; a reimport lists nothing; paging by one sees every thread once; a v13 archive gains change numbers in place, also when two commands open it at once | pass | `python3 -m unittest tests.test_changed_since` |
| ISC-18 | bash | an owner-export thread has no expiry stamp and keeps its derived rows at any age; an agent-fetch thread is stamped in ms from its oldest arrival; an export that claims a fetched message lifts the stamp, unless the thread holds another fetched one | pass | `python3 -m unittest tests.test_retention tests.test_owner_export_claim` |
| ISC-13, ISC-14, ISC-16 | bash | `fetch` through a fake Executor stores raw bytes 0600 under the agent-fetch door and stamps expiry; a refetch adds nothing; an unknown payload is `unsupported_schema` and writes nothing; only the three read tools are called; an uninitialized account calls nothing | pass | `python3 -m unittest tests.test_agent_fetch` |
| ISC-15 | bash | `agentfetch.py` may start a process but holds no network module | pass | `python3 -m unittest tests.test_inference_boundary tests.test_agent_fetch` |
| ISC-25 | bash | the REST route is refused on and after 2027-02-01; a namespace inside `tools.google.api.gmail` is refused before any call; the MCP route calls only `<ns>.list_labels`, `search_threads`, `get_thread` and `get_message` | pass | `python3 -m unittest tests.test_gmail_mcp` |
| ISC-25 | manual | one fetch through the real Gmail MCP server as an Executor app | 0 errors | 2026-12-23, one original MIME message imported, SQLite integrity check passed |
| ISC-26 | bash | a body-only message keeps its bytes; one Google will not give as RAW becomes a `record` with no file, its JSON hashed, attachments without bytes; `thread` reads it by thread id with no reply id; the schema refuses a record with a file and a `mime` row turned record | pass | `python3 -m unittest tests.test_gmail_mcp tests.test_raw_form` |
| ISC-27 | bash | a Takeout of a recorded message replaces it: `mime`, `owner-export`, the export's headers, attachments and search text, the record's text gone from search | pass | `python3 -m unittest tests.test_gmail_mcp.GmailMcpFetchTest.test_a_later_owner_export_replaces_the_record_with_the_original_bytes` |
| ISC-28 | bash | `forget` without `--yes` counts and changes nothing; with `--yes` it removes only agent-fetch rows, their files, image files, senders, search rows and emptied threads; a fetched message a Takeout also holds survives; an image another account or an exported message names by another spelling of its path survives | pass | `python3 -m unittest tests.test_gmail_mcp` (the `forget` tests, `test_an_export_of_a_fetched_message_keeps_it_through_forget` and the two `..._by_another_spelling` tests) |
| ISC-37 | bash | after `forget`, `threads --changed-since <before>` lists the shrunk thread with its new count, once; the emptied thread is not in `threads`, `thread` (`usage`), search or `stats`; a dump of every table of the archive holds neither its thread id nor the id of a forgotten message, and still holds the shrunk thread's id and the owner-export message's | pass | `python3 -m unittest tests.test_gmail_mcp.GmailMcpFetchTest.test_forget_lists_a_shrunk_thread_and_leaves_no_id_of_an_emptied_one` |
| ISC-38 | bash | a fetched message whose refetch had other bytes is named in the ledger; after `forget --yes` no ledger row names it, the owner-export message's ledger entry stays, the chain of `prev_hash` and `row_hash` verifies from the first row, the last row is a `forget` row with counts, and `UPDATE ledger` and `DELETE FROM ledger` still abort; a distinctive word of a forgotten message is in no row of any table (dumped, shadow tables included), is no term of the two index tables and is in no byte of the database file, while a kept message's word is still in all three | pass | `python3 -m unittest tests.test_gmail_mcp.GmailMcpFetchTest.test_forget_leaves_no_forgotten_message_id_in_the_ledger tests.test_gmail_mcp.GmailMcpFetchTest.test_forget_leaves_no_word_of_a_forgotten_message_in_any_table` |
| ISC-34 | bash | a Takeout and a gog export with other bytes each replace a fetched copy, and a later fetch restores no file and counts no error: `owner-export`, `mime`, the export text searchable, the fetched text and raw file gone, and `forget` keeps the owner copy | pass | `python3 -m unittest tests.test_export_bytes_win` |
| ISC-35 | bash | an mbox over 512 MiB imports with no flag and reports its budget; a small export reports 512; a gog export of 19 GB reports 65536; the flag wins | pass | `python3 -m unittest tests.test_import_limits.BudgetFromExportTest` |
| ISC-36 | bash | an archive whose `owner-export` row names a fetched file (other bytes or the same) is converged by importing the export again: export bytes and text win or the row repoints, the fetched file is gone, `forget` keeps the owner copy, a second import changes nothing | pass | `python3 -m unittest tests.test_owner_export_claim` |
| ISC-29 | bash | a wheel in a fresh venv gives `mailcrawl` and runs the README quick start | exit 0 | `scripts/wheel-install.sh` |
| ISC-30 | bash | every `mailcrawl` line in the README and skill parses | pass | `python3 -m unittest tests.test_doc_commands` |
| ISC-31 | bash | the skill folder would publish | `Would publish mailcrawl@<version>` | `clawhub publish .agents/skills/mailcrawl --slug mailcrawl --dry-run` |
| ISC-39 | bash | incremental MCP input, retry, boundaries and independent SQLite cursor | pass | `python3 -m unittest tests.test_incremental` and private archive readback |
| ISC-40 | bash | package version, installation and previous archive | pass | `scripts/release-tag.sh v0.2.0`, wheel tests and isolated upgrade |
| ISC-41 | bash | Test both release files outside the checkout | one known hit, zero duplicate additions | `scripts/wheel-install.sh` |
| ISC-42 | bash | Render and exercise the tap with the local source archive | install and test pass | Homebrew |
| ISC-43 | bash | Check the packaged skill and its examples | dry run and command checks pass | ClawHub and installed CLI |
| ISC-44 | assert | Install a wheel and query a synthetic archive through CrawlBar | Correct counts, timestamps, bounded hits and no archive changes | CrawlBar CLI |
| ISC-45 | assert | Exercise registration and refresh with a fake Executor | No overwrite, no writes upstream, no connection change | CrawlBar CLI |
| ISC-46 | assert | Interrupt a migration, race two opens and drive installed packages | One backup, complete rollback or upgrade, separate recovery | `tests/test_upgrade.py` and `scripts/check-upgrade.py` |

## Verification

- ISC-46 — 2026-12-24. An isolated Homebrew upgrade from 0.2.2 to a local test revision preserved the synthetic database checksum until first writable open. The upgraded schema 18 and recovered schema 11 each retained two messages and the sync checkpoint. The wheel and source archive passed the installed CLI drive.

- ISC-44 — 2026-12-24. Tested the installer against a packaged CrawlBar candidate with a bundled MailCrawl manifest. A fresh profile and an untouched default both accepted registration. A selected account, an external file under another name and a previous registration remained intact. The published 0.2.1 CLI also reported five messages and three conversations through the built-in status command without an external manifest. All mail was synthetic.
- ISC-44 — 2026-12-24. The 0.2.1 wheel registered a synthetic account with CrawlBar 0.8.0. `scripts/check-crawlbar.py` found five messages, three conversations and one keyword hit. Status, doctor and search preserved the database bytes. An isolated default install refused search and refresh, reported unknown freshness before any sync and preserved other app settings.
- ISC-45 — 2026-12-24. The installed CrawlBar CLI refreshed through a synthetic Executor, issued one search and advanced from stale to current. Registration refused a duplicate without overwriting either file. `tests/test_crawlbar.py` rejected a mismatched connection before any call. No live mailbox or public release was used.

- ISC-24 and ISC-39 — 2026-12-23. Regression tests reproduced a fetched reply in a selected export, a substituted normalized message ID and an empty Gmail page with another page available. Strict preparation now rejects either batch without leaving output. Sync follows the continuation token and rejects cycles and omitted content.

- ISC-41 — 2026-12-23. Both local 0.2.0 packages installed outside the checkout. The sample found proposal-v7.pdf once, reimported zero and cleaned up on missing input. Both rejected a wrong filename. The release step rejected changed bytes, an extra file and an incomplete manifest. Local macOS and Linux proofs passed. The Linux suite skipped the macOS ACL fixture. GitHub Actions and the public download remain untested for this tag.
- ISC-42 — 2026-12-23. A temporary tap installed the local sdist using the proposed template. Style, strict audit and the formula test passed on macOS. Separately, the tap verified the public v0.1.0 attestation and checksum. Its v0.2.0 update requires the future public artifact.
- ISC-43 — 2026-12-23. ClawHub returned would-publish for four files under mailcrawl 0.2.0. Workbench accepted the tree. The review signal matched the local MCP description. The two isolated prompts selected mailcrawl for archive search and no skill for a Gmail write. No registry update or mailbox interaction was part of these tests.

- ISC-39 — 2026-12-23. Bounded reads through Gmail MCP reconciled the archive without changing owner records. The incremental tests exercise pagination, interval boundaries, connection changes, incomplete reads, retry and checkpoint reset.
- ISC-40 — 2026-12-23. The 0.2.0 wheel upgraded a synthetic 0.1.0 archive, preserved search and added no duplicates on replay. The wheel and source archive both included the two Knowledge helpers.
- ISC-24 — 2026-12-22. OpenClaw processed ten selected conversations and wrote ten checkpoints. A repeated run preserved the existing pages.
- ISC-25 — 2026-12-23. A bounded read through Executor and Google's Gmail MCP server succeeded with gmail.readonly.
- ISC-26 — 2026-12-23. An attachment-related RAW refusal without an error code retried once with FULL_CONTENT. The stored record contained no attachment bytes.

- ISC-1 — `test_inference_boundary.py`, provider access.
- ISC-2 — `test_inference_boundary.py` and `test_zz_no_model_import.py`.
- ISC-3 — `test_private_files.py`, archive permissions.
- ISC-4 — `test_cli.py` and `test_gog_native.py`, unsupported layouts.
- ISC-5 — `test_no_credentials.py` and the F0 scan of 2026-12-09.
- ISC-6 — Test Strategy, Takeout run of 2026-10-11.
- ISC-7 — Test Strategy, Takeout reimport of 2026-10-11.
- ISC-8 — F1, full account import and reimport of 2026-12-10.
- ISC-9 — README Status compared with F1 import counts.
- ISC-10 — `test_intake_door.py`, door constraints.
- ISC-11 — `test_intake_door.py`, v11 migration.
- ISC-12 — `test_archive_key.py`.
- ISC-13 — `test_agent_fetch.py`, synthetic Executor response.
- ISC-14 — `test_agent_fetch.py`, unknown payload.
- ISC-15 — `test_inference_boundary.py`, network imports.
- ISC-16 — `test_agent_fetch.py`, Executor call boundary.
- ISC-17 — `test_retention.py`, fetch expiry.
- ISC-18 — `test_retention.py` and `test_owner_export_claim.py`.
- ISC-19 — `test_retention.py`, expired reads and purge.
- ISC-20 — `test_thread_read.py`, normalized rows.
- ISC-21 — `test_changed_since.py`, ordering and pagination.
- ISC-22 — `test_read_mcp.py` and the F5 pipe test of 2026-12-08.
- ISC-23 — `test_knowledge_reader.py` and the F6 snapshot run of 2026-12-09.
- ISC-26 — `test_gmail_mcp.py` and `test_raw_form.py`.
- ISC-27 — `test_gmail_mcp.py`, export reconciliation.
- ISC-28 — `test_gmail_mcp.py`, removal and retained owner copies.
- ISC-29 — `scripts/wheel-install.sh`, fresh install and quick start.
- ISC-30 — `test_doc_commands.py`.
- ISC-31 — F7, recorded ClawHub dry run and README checks.
- ISC-32 — `test_account_alias.py`.
- ISC-33 — F7, release attestation and Homebrew installation.
- ISC-34 — `test_export_bytes_win.py`.
- ISC-35 — `test_import_limits.py` and the F1 automatic budget run.
- ISC-36 — `test_owner_export_claim.py`.
- ISC-37 — `test_gmail_mcp.py`, changed and emptied threads.
- ISC-38 — `test_gmail_mcp.py`, forgotten IDs in the ledger.

## Harness

```yaml
surface: cli
launch: python3 -m mailcrawl --home "$ARCHIVE" --json init --account personal --email ada@example.com
ready: python3 -m mailcrawl --home "$ARCHIVE" --json stats --account personal
doctor: make check
drive: python3 -m mailcrawl --home "$ARCHIVE" --json import gog-export --account personal --dir testdata/fixtures/gog-export/native
seed: testdata/fixtures/gog-export/native
isolation: ARCHIVE is a fresh mktemp -d directory per run
evidence: the JSON lines each command prints
teardown: rm -rf "$ARCHIVE"
```

## Decisions

- 2026-12-24. Use one explicit account per CrawlBar registration. The packaged CLI supplies the manifest and local reader. Search exposes private snippets and refresh contacts Executor, so each needs a separate opt-in. The installer leaves existing custom integrations alone.

- 2026-12-23. Build once in the read-only job. Verify the installed files and compare the entire two-file checksum manifest before attestation. Keep the tap preview and the skill dry run separate from publication.


- 2026-12-07: mailcrawl is the archive and read surface. The OpenClaw Knowledge scribe stays the consumer that turns mail into knowledge.
- 2026-12-07: two intake doors with their own rules (ADR 0001, proposed).
- 2026-12-07: Executor is the only path for agent fetch (ADR 0002, proposed).
- 2026-12-07: L3 and L2 drafted by Adam and confirmed by the owner ("Confirmo").
- 2026-12-07: the door has no default. Triggers refuse an empty or unknown door from any writer, so a forgotten door fails loudly. ISC-12 (provider-neutral key) waits for the first non-Gmail or agent-fetch row, which is when it is first needed.
- 2026-12-07: Aegis's review found that two commands opening a v11 archive at once could both add the door column (5 of 12 pairs failed). The v11 step now takes the write lock and re-reads `user_version` under it (commit 9af77b6). The older steps (v1 to v10) have the same pattern without a lock. They are left alone because only archives older than v11 reach them, and they are named here as a known gap.
- 2026-12-08: ISC-12 was built ahead of the first non-Gmail row, on the owner's go after #71 merged. The row's only identity is still `gmail_message_id`, so the database fills a missing key as `gmail:<alias>/<id>` (an `AFTER INSERT` trigger). The importers and test fixtures did not change. A future provider writes its own key, and the shape and uniqueness guards check it. The 49 Gmail-specific `gmail_message_id` uses stay, since they belong to the Gmail importers.
- 2026-12-08: the same schema change (#71) broke verify drives twice, the wheel fixtures and then `rules-v0` and `stats-dry-run`, because their fixtures write raw SQL and nothing ran them. The second time earned a check: `make check` now runs those seven drives (R14), and the Harness `doctor: make check` now covers them; `make drives` fails on both past fixtures. It pins the checkout it runs in and writes to its own evidence directory, so a caller's exported `REPO_ROOT` or `EVIDENCE_DIR` can neither redirect it to another checkout nor overwrite the caller's evidence (Aegis, first review); its printed rerun names the verifier by absolute, quoted path, so it reproduces the failure from any shell (second review).
- 2026-12-08: the owner asked for overnight work without him ("vou dormir preciso que trabalhes autonomo non stop com o plano") and allowed merges that pass our rules. F3 waits on its Executor fog and F4 on the fog above, so ISC-21 went next. The cursor is a change number, not a time: one import stamps many messages with the same second, so a time cursor would drop or repeat threads at a page boundary. Triggers on `messages` give a thread the next number when a message is added to it or moved into or out of it, so no writer can forget it. A label refresh is not a change yet; the thread reader (ISC-20) decides whether labels are part of what a consumer reads. Aegis's first review found a gog reimport that corrects a message's date left the cursor behind, which a real Takeout-then-gog owner hits; a third trigger now moves the thread whenever a readable message field changes value.
- 2026-12-08: the owner settled F4's fog: "sim, conta à hora em ms", meaning the 30 days count from arrival, kept in milliseconds. A trigger stamps a thread's `derived_expires_at_ms` as its oldest agent-fetch `imported_at` × 1000 plus 30 days, so a thread with any agent-fetch message follows the stricter rule (ADR 0001). Every `connect()` deletes the derived rows of expired threads. A read-only reader (the review queue) hides them, and the Jev battery and search reranker store nothing for an expired thread, (Aegis review of slice 1 found all three). Round 2 found that the per-query `any-answers` row, stored under `thread_pk` 0 while every thread was young, outlived their expiry; nothing reads it, so it is no longer stored. Derived rows are embeddings and stored model answers (`jev_answers`, `jev_rerank`), which the addendum names; `decisions` are the owner's triage state and stay. Slice 1 covers the Jev tables. Vectors need `sqlite-vec` loaded, so their purge goes in `require_vec`, the one place vectors are opened, as slice 2; ISC-17 and ISC-19 tick after it. Arrival precision is the importer's second, so the ms stamp is exact but no finer than that. A message seen through both doors keeps the door it arrived with first; lifting the rule when an owner-export copy exists belongs to F3, which writes the first agent-fetch row.
- 2026-12-08: the owner asked to push mailcrawl as far as possible today and to install what is needed, so `sqlite-vec` and `pillow` went into the repo's ignored `.venv` (the heavy embedding models did not). With them the vector tests run instead of skipping. Slice 2 deletes the `vec_classification`, `vec_search` and `vec_image` rows of expired threads in `require_vec`, and `embed` checks `derived_expired` once per thread before storing anything, so every vector writer goes through that one gate. CI still has no `sqlite-vec`, so the two new tests skip there and run only where the `vectors` extra is installed.
- 2026-12-08: tests that call the CLI with `--home` alone wrote synthetic accounts into the owner's real `config.toml`, because `--config` defaults there. Seen in three test files on `main` and again in two branches, so it earned a check: `make test` runs under `scripts/config-guard.sh`, which fails if a run changed or created that file (R17). Under a fake home the guard failed at `b2c2948` and passes once those calls pass `--config`. Aegis's first review found that restoring the file could overwrite a change another process made during the run, and that a failed copy left it empty; the guard now never writes the file, and keeps the earlier content in a temp copy it names. Round 2 found that a write between the hash and the copy could make that copy newer than the hash, and that an unreadable file read as a change; the guard now hashes its own copy, and an unreadable file gets its own message.
- 2026-12-08: agent fetch through Executor's Google app reads Gmail over REST, which ADR 0001 forbade for Workspace. ADR 0001 now carries a dated exception until 1 February 2027, when the addendum applies, and ISC-25 holds the move to Google's MCP server or `gwscli` before that date. The move waits because the Gmail MCP server returns no raw MIME for messages with attachments. The constraint here, CONTEXT and proposed rule P3 state the same dated rule, and the settled fog is gone.
- 2026-12-08: F3's fog is settled by prototype, and ADR 0002 is accepted. Executor's Google app returns Gmail's own list, get (`format=raw`) and label-list answers, so `fetch` reads the original message bytes and builds rows through the same parser as the exports; nothing new to trust in between. `fetch` calls only those three read tools, through the `executor` CLI as a child process, and never opens a socket itself. It keeps each message's bytes under `<home>/<alias>.raw/` (0700, files 0600) by their sha256. The receipt clock is Gmail's `internalDate`. The account is checked before Executor is called, so an uninitialized account is refused before any call. The rule for a message seen through both doors stays as F4 left it: first door wins. Aegis's first review found that a bad answer after good ones left the good messages' bytes on disk with no row pointing at them; every answer is now checked before any byte is written. A failure in the database write after that still leaves the bytes, named by their hash, so the next fetch reuses them.
- 2026-12-08: ISC-20's `gmail-normalize` shape lives upstream in `openclaw/openclaw` (`extensions/knowledge/skills/knowledge-source-ingest/scripts/gmail-normalize.mjs`); the local OpenClaw checkout predates it. `mailcrawl thread --id` ports the parts of that script that shape a row (addresses, the automated-sender test, the calendar subject test, quoted-reply removal, the row and its hash) and is held to the script's own output for its test thread at `4db56b1`, pinned in `testdata/contracts/`, so a change on either side fails the test. Not ported: the `text/calendar` part check, because mailcrawl keeps no MIME part parameters. Aegis's first review found two gaps a real reply hits: the reader used the cleaned `body_text`, which cuts everything after the first "On … wrote:" line and so dropped reply text written below a quote, and it ignored a no-reply `Reply-To` when marking a bot author. Both now follow upstream: quotes are stripped from `body_text_raw`, and a no-reply `Reply-To` makes `author_bot` 1. A test imports a real mbox message with both and fails without each fix. Round 2 found that a reply sent only as HTML loses its `>` markers when the blockquote becomes text, so the quoted message was credited to the replier. An `On … wrote:` line with no `>` line after it now ends the message, and a test imports an HTML-only reply and fails without it. Round 3 found that this also cut a sender's own "On Tuesday, Ada wrote:" summary and the commitment after it; the cut now needs an address in the attribution, as mail clients write it, and a test with that message fails without it. Round 4 found that an HTML attribution with a name and no address then credited the quote to the replier again; the cut now needs an address, a year or a time, which every client attribution carries and "On Tuesday, Ada wrote:" does not, and a test holds each of the three messages. Round 5 found a dated plain-text summary lost the same way. Every round traded one guess for another, because an HTML-only body had lost its quote marks, so the fix moved to the root: HTML becomes text with each blockquote line prefixed `> `, and the reader no longer guesses, so an unmarked `On … wrote:` line stays as upstream treats it. The cost, accepted: a blockquote's text leaves `body_text` and search for HTML mail imported from now on. Aegis then found that an archive stored before the change kept the old text, because a reimport skipped a message it already had. A reimport of the same bytes from a gog export or an agent fetch now re-derives `body_text_raw`, `body_text` and both search indexes, and a test builds the old state and fails without it. An mbox reimport does not: by design (#20) it skips the body of a stored message to keep reimport memory low, so a Takeout-only HTML reply keeps its old text until a re-derive that knows which rows need it; that needs a schema marker and is the owner's call. Model answers and vectors made from the old text are not recomputed. Tests hold all three messages and fail without the converter change. The same command, run on an imported fixture, fed Knowledge's `source-manifest.mjs snapshot` with exit 0, which is most of ISC-23; ISC-23 stays open until the scribe's reader is settled (the F6 fog).
- 2026-12-08: the read-only MCP (ISC-22) is a stdio server in the standard library, not an SDK, so it adds no dependency and stays inside the network fence. Read-only is held by how it opens the archive (`mode=ro` and `query_only`), not by care in each tool, so a later tool cannot write by mistake; R15 maps it. Search runs the keyword path only, because the vector and reranker paths store derived rows and purge on open, which a read-only connection refuses. Aegis's first review found two gaps: `k` capped only the vector leg, so a keyword search returned every hit (now cut to `k`), and a read leaves SQLite's `-wal` and `-shm` sidecars. The sidecars stay: a WAL the session creates stays empty and a writer's WAL is left unchanged, the `-shm` holds only SQLite's index, and deleting them could race a writer, so a test holds that a session adds nothing but them, with an empty WAL. Round 2 noted that the `-shm` is not empty and that an archive in a read-only directory cannot be opened; both are now in the SPEC, and the second is SQLite's own rule for WAL databases. The full-diff review found that a TOML syntax error in the config, which an owner makes while editing it, ended the whole MCP session; `load_config` now turns an unreadable or unparsable file into a usage error, so the tool call fails and the session keeps answering (the CLI gets the same clean error), and a test holds it.
- 2026-12-08: the owner chose to re-derive Takeout-only rows too. Each message row now records the text rule that wrote it (`text_rule`, schema v16; rows from before are NULL). The mbox reader skips a stored body only when its row is on the current rule, so the first Takeout reimport after this change parses and re-derives older rows, and later reimports stay header-only (the reimport RSS test still sees the baseline). The re-derive stamps the rule, so each row is re-derived once. A row the gog export wrote that an mbox file also carries stays NULL until a gog reimport stamps it, so the mbox reader parses it each time until then. The v15 step takes the write lock like the others (R11), and its concurrency test fails without the re-read. Model answers and vectors made from old text are still not recomputed. Aegis then held that a user who has not reimported still gets the old attribution with no sign of it, and that only the same bytes refresh a row: a newer export or another source's copy does not. `mailcrawl thread` now writes a warning to stderr naming how many messages an older rule stored, and the MCP `thread` tool adds it as a second `content` item. Round 5 found that a script reading only stdout, or an MCP client reading only `structuredContent`, still missed it, and that the remedy was wrong for `fetch`. The CLI now exits 4 after writing the rows when any are on an older rule, the MCP result carries `older_rule_messages` beside `rows`, and the warning says that matching message bytes refresh a row: the same export file again, or `mailcrawl fetch` again. The rows stay byte for byte what the upstream contract fixes, and a test holds the exit code, the count, the warning and the rows before and after a reimport. The owner chose this sixth round over publishing with a follow-up. Round 6 found that the count ran its own query and so counted drafts the rows leave out: a thread whose only older row was a draft exited 4. The reader now counts the messages it returns, from the same list, so the two cannot disagree, and a test with a draft fails without it. The owner then moved the text rule into the thread-read layer, so that layer is complete on its own. Round 7 found that the warning promised any import of the same bytes would refresh a row, but a Takeout import leaves a row a gog export or a fetch stored to that source. The warning now names the source that refreshes each kind of row, and a test holds both: a Takeout import leaves a gog row stale and a gog reimport refreshes it. The owner set this as the final round; later findings that a normal user does not hit become issues.
- 2026-12-09: the owner chose the 1 February 2027 deadline as the next gap. The addendum (24 November 2026) names the Google Workspace CLI as a Google MCP, so `gwscli` and Google's Gmail MCP server both qualify, and both serve the same Gmail tools: `get_message` gives raw MIME only for body-only messages and no tool gives attachment bytes. ADR 0003 keeps Executor as the one door, asks for raw first and stores a structured record otherwise, lets a later export complete the row, and adds a command that forgets agent-fetch mail when the owner revokes access, which term 2(d) requires and the plan had missed. A live call waits on the owner's Google Cloud project with the Gmail MCP service and an OAuth client marked for AI agents.
- 2026-12-09: ADR 0003 is built against Google's published tool reference, read that day. `--executor-namespace` names the app because Executor's path for a proxied MCP app is unknown until it is connected, so no namespace is guessed. `search_threads` shows at most five messages per thread, so the fetch lists thread ids and reads each thread's message ids with `get_thread`; reading only the search answer would have dropped the older messages of long threads. The form is a schema column (v17) with triggers, so a record with a file, or original bytes turned record, is refused by the database. An owner export of a recorded message replaces it in place, door included, and the mbox reader now parses such a row instead of skipping it. `forget` acts on rows whose door is still `agent-fetch`, which by construction have no owner-export copy. The REST tests run with the clock pinned to 15 January 2027 so they keep passing until the REST route is deleted. The builder agent stopped after the schema slice when its shell was blocked; the rest was finished here. ISC-25 stays open until one live call.
- 2026-12-09: the non-author review of `a505df1` failed it. `forget` deleted a fetched body-only message that a Takeout also held, because an export left the row on the `agent-fetch` door; the "first door wins" rule from F4 and ADR 0003's "no owner-export copy" could not both hold. The door now moves to `owner-export` when an owner export brings a message an agent fetched (same bytes, a reconciled gog and Takeout pair, or a replaced record), and the mbox reader parses agent-fetch rows so it can. A conflicting copy moves nothing. The thread's expiry stamp stays, which is stricter than needed. The same review found `forget` left attachment images and harvested senders behind; it now removes images no other attachment points to and senders only that mail named, unless the owner decided about them, and takes its lock before it reads what to forget. Each fix has a test that failed at `a505df1`.
- 2026-12-09: round 2 (on `2de4805`) found the image cleanup unsafe across accounts: images live in `<home>/images/`, shared by every account in that home, and `forget` checked only its own archive, so forgetting one account deleted a logo another still used. `forget` now keeps an image that an exported message of its account or any attachment in another archive in the home points to, decides that inside its lock, and `image_files` counts only what it deletes; a two-account test failed before the fix. The review also showed a Takeout moves the door even when its bytes differ from the fetched ones, keeping the fetched text and file; SPEC now says so. Whether keeping the fetched bytes in that case meets term 2(d) is the owner's call. The expiry stamp a moved thread keeps drops its vectors and model answers after 30 days, which was already true before; it becomes an issue, not a blocker.
- 2026-12-09: K would not publish on a PASS that covered only the last delta, and flagged a test address on `hive.example.com`. The address is a reserved subdomain, but it became `hive@example.com` in the unpushed last commit (`74e7e24`). A full-range review of `0805e10..74e7e24` then found the daily refetch broken: a record's hash covers `labelIds` and `historyId`, which Gmail changes as the owner reads and files mail, so a refetch counted as a conflict and left labels frozen. A fetched record now refreshes a stored record (JSON, hash, history id, labels), or only the labels of a stored original; a test that changes a record's labels and history id between two fetches failed before the fix. ADR 0003 decision 2 now names `get_thread`.
- 2026-12-09: the owner asked for F1 and F6 to be finished without stopping. ISC-23's fog is settled by a local run: the reader ships in this repository as `scripts/knowledge/mailcrawl-read.mjs`, with the commands and output of Knowledge's Composio `gmail-read.mjs`, so the scribe's procedure changes only in which reader it runs; offering it upstream stays the owner's call. The reader asks mailcrawl for the thread in Gmail's own thread shape (`thread --format gmail`), built from the stored raw body text, so Knowledge's unchanged `gmail-normalize.mjs` does triage and rows, and its rows match `mailcrawl thread` byte for byte. The one known difference is a message mailcrawl marked from me through another owner address, which upstream cannot see. Its `list` does not drop bulk or owner-only threads, as the Composio reader does through Gmail search; the upstream triage prefilter does that. `threads` now names the account address so the reader's `check` can print it.
- 2026-12-09: the owner asked to release mailcrawl on ClawHub like the other crawlers (discrawl and slacrawl ship a skill in their repo and on ClawHub). The skill lives at `.agents/skills/mailcrawl/`, as theirs do, with a README and banner in the owner's skill style (banners made by K). The quick start found that account aliases are a closed list (`thehive`, `vcl`, `personal`) in `paths.py`, `taxonomy.py` and a `CHECK` on `accounts.alias`, so a friend could use only `personal`. Opening it needs a v18 table rebuild, more than this change, so it is its own pull request and the quick start uses `personal` meanwhile.
- 2026-12-10: the 19 GB account needed `--max-import-mib 65536` by hand, and a friend would not know the flag (ISC-35). The budget now follows the export: four times its bytes on disk (the mbox file, or every regular file under the gog export root), at least 512 and at most 65536, so the proven case lands on the maximum and a small export keeps the default. The budgets still stop a runaway input, bounded by what is really on disk. Four times is read from one account (it failed at 0.9 times, passed at 3.6 times), not tuned; a second large export may move it. The reply reports `max_import_mib`; the ledger and the `import_runs` row do not, because that needs a schema change.
- 2026-12-10: the owner decided #96: the export wins. When an owner export of a fetched message has other bytes, the export replaces the fetched copy, as ADR 0003 point 4 already said for records; the code had kept fetched `mime` bytes under the `owner-export` door (Takeout) or counted the export as an error (gog). Every difference replaces, cosmetic ones included, because a kept copy that differs is still bytes an agent fetched; fetched rows are only the recent tail, so the cost stays small. Image files of a replaced copy are left to the existing image rules; a follow-up covers them if a real case shows an orphan.
- 2026-12-10: #94 and the repair of archives written before #104. The owner's export is the whole of what governs a message it holds, so a claim now ends agent-fetch retention too: each import recomputes a thread's expiry stamp from its remaining agent-fetch messages, which replaces the 2026-12-09 line that left the stamp as "stricter than needed" and makes ISC-18 hold for claimed threads. A row on the `owner-export` door that names a file in `<home>/<alias>.raw/` can only be a fetched copy a claim kept (gog rows name the export dir, Takeout rows `mbox:`), so importing the export again replaces it when the bytes differ and repoints it when they match, then deletes the fetched file through the same after-commit rule. `import mbox` no longer skips such a row as already stored. No migration: the repair is the next import of the owner's own export, the one thing that holds the right bytes. Review found that a fetch meeting an owner-export row with the same bytes left its freshly written file unreferenced, so every file a fetch writes now goes through the after-commit same-file check; and a stored path that cannot be compared (a relative home used from another folder) now counts as naming the file, so the check deletes only when it is sure.
- 2026-12-10: the owner decided #95 on the strict reading: after `forget` the ledger holds no id of a forgotten message. The ledger stays append-only for everything else. `forget` rewrites, in its own transaction, the `detail_json` of only those rows that name a forgotten id (`conflicts` entries and `reconciled` entries; the ids are removed, not the rows), chains `prev_hash` and `row_hash` again from the first rewritten row to the end with the same function that writes a row (`mailcrawl/ledger.py`, which `import` now also uses), and appends one `forget` row with the counts of messages and ledger entries erased, never an id. The `ledger_no_update` trigger is dropped and recreated inside that transaction (SQLite DDL rolls back with it), so it exists at every moment another connection can see; `ledger_no_delete` is never touched, so no row can vanish. Rejected: a delete of the rows (breaks the numbering and says nothing happened), a second table of erased ids (keeps the ids), and a hash of the id (a message id is guessable from a mailbox). The cost is that a hash chain checked against an earlier copy of the archive no longer matches from the first rewritten row; the new `forget` row says why. The `ref` of a fetch row is a digest of raw hashes, not an id, and stays.
- 2026-12-10: #92, on the strict reading the owner took for #95 (taken on his behalf by the lead; he may override): a reader of `threads --changed-since` must learn what `forget` changed, but only about threads that survive. `forget` gives every thread it shrinks the next change number and recounts the threads through the import's own recompute (count, dates, subject, image-only), so the reader lists them with their new `msg_count`. A thread it empties is deleted with its decisions, mutes and derived rows, as before, and nothing replaces it: no tombstone row, because that row keeps the thread's Gmail thread id (usually the id of the forgotten message), and the strict reading of Addendum term 2(d) leaves no id an agent fetched. An earlier version of this fix (5aec623) kept such a row with `msg_count` 0; it is removed. Rejected: a second table of deleted thread ids (keeps the ids, and needs a migration of every archive and a new number sequence), and a hash of the thread id (a thread id is guessable from a mailbox). The cost is that a reader cannot learn an emptied thread is gone. The Knowledge reader (`scripts/knowledge/mailcrawl-read.mjs`) lists only threads whose newest message is at or after its cutoff, so it could not retract a page from an emptied thread even with a tombstone; that stays a follow-up for ISC-24, with the other ways it can learn what `forget` removed.
- 2026-12-10: the strict #95 reading covers words too, not only ids. Both full-text tables are contentless, so deleting a message only writes a delete marker and its words stayed in the index segments (found in the failing dump of 5aec623). `forget` now runs the FTS5 `optimize` command on `msg_fts` and `msg_trigram` inside its transaction, which merges every segment and drops the deleted entries, and turns on `secure_delete` so freed pages are zeroed in the database file. Measured on a synthetic archive of 20,000 messages (346 MB, 250 words each, 200 forgotten): `optimize` takes 1.3 s for both tables, so about 7 s for 105,000 messages if it scales linearly (not measured). Without `secure_delete` the old words stayed in free pages of the file (23 hits in a probe); with `secure_delete` and `optimize` there were 0. The vector tables need nothing more: sqlite-vec clears a deleted vector itself (probe, with and without `secure_delete`). Not covered: pages freed by operations before this fix, which stay as they are, and a copy of the archive made earlier.

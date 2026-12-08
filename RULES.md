# Rules and what enforces them

A rule lives at the highest level that holds it: architecture first, then types, then a lint or CI check whose error names the fix, then a test. Prose is last. Locally, `make check` runs the unit tests, the verify drives whose fixtures write raw SQL (`make drives`) and `scripts/hygiene.sh`. CI runs `.github/workflows/check.yml` and `verification.yml`.

## Rules

| # | Rule | Enforced by | Failed on |
|---|---|---|---|
| R1 | No writes to any mail provider. | Architecture: the package has no provider client and no send, label or delete path. Test: `tests/test_inference_boundary.py` `test_network_and_process_imports_are_caught_outside_their_modules` refuses network and process imports outside their owning modules | n/a: by design from the first commit |
| R2 | No language model on the crawl path. Model calls happen only at declared inference points, off by default. | Tests: `tests/test_inference_boundary.py` (`test_package_has_no_model_call_outside_a_point`, `test_declared_points_are_off_by_default`), `tests/test_zz_no_model_import.py` | `test_planted_violation_is_caught` plants a call and proves the check fails |
| R3 | Thread text leaves the machine only when config sets `allow_remote`. | Tests: `tests/test_jev.py`, `tests/test_config_preservation.py` | Commit `9efad77`, where the Jev client could post without the flag |
| R4 | An export whose fields are not a verified contract exits `unsupported_schema`. | Tests: `tests/test_cli.py`, `tests/test_gog_native.py` `test_empty_directory_is_an_unsupported_layout`, `tests/test_mbox.py` | n/a: by design |
| R5 | Archive files, `-wal` and `-shm` included, are mode 0600. New directories are 0700. | Tests: `tests/test_private_files.py` | Commit `6aa3d5b`, which created archives without private modes |
| R6 | Importing the same export twice adds nothing. | Tests: `tests/test_ingest.py` `test_import_is_idempotent_and_keeps_body`, `tests/test_mbox.py` `test_gog_reimport_counts_the_same_rows_as_reconciled_again` | Owner's real Takeout run, 2026-10-11: second import added 0 of 2,055 |
| R7 | No real mail, credentials, keys or databases are tracked. Fixtures use `example.com`. | Check: `scripts/hygiene.sh` (forbidden file types, secret shapes, ignore rules) | `docs/READINESS.md` must-fix 3: registered domains in test blobs |
| R8 | Import refuses symlinks, FIFOs and paths that leave the export root. | Tests: `tests/test_import_security.py`, `tests/test_protected_path.py` | Commit `c0d9ca5`, a protected name reached through a symlink |
| R9 | Every stored message records its intake door, `owner-export` or `agent-fetch` (ADR 0001). | Schema: triggers `messages_door_insert` and `messages_door_update` in `mailcrawl/schema.py` refuse an empty or unknown door, from any writer. Architecture: `ingest.DOOR_BY_SOURCE` maps each importer to its door, and an unknown source has no door. Tests: `tests/test_intake_door.py` | `test_missing_or_unknown_door_is_refused` plants an empty, blank and unknown door. On introduction the triggers refused 94 existing test fixtures that wrote messages with no door |
| R10 | Every message has one archive key, `provider:account/message-id` (ADR 0002). | Schema: unique index `msg_archive_key`, and triggers `messages_key_shape`, `messages_key_fill` and `messages_key_update` in `mailcrawl/schema.py`. A Gmail row without a key gets `gmail:<alias>/<id>` from the database, and an empty, malformed or repeated key is refused. Tests: `tests/test_archive_key.py` | `test_empty_malformed_or_duplicate_key_is_refused` plants an empty key, a key with no provider, no account or no id, and a duplicate |
| R11 | A migration step from v11 on takes the write lock and re-reads `user_version` before it changes the schema. | Tests: `test_two_commands_opening_a_v11_archive_together_both_succeed` `..._v12_...`, `..._v13_...`, `..._v14_...` and `..._v15_...`, 12 pairs of real CLI processes each | Aegis's review of PR #70: two `stats` commands on a v11 archive failed in 5 of 12 pairs. Steps v1 to v10 have no lock yet, and only archives older than v11 reach them |
| R12 | A thread gets the next change number whenever a message is added to it, moved into or out of it, or has a readable field change value. | Schema: unique index `thread_change` and triggers `threads_change_on_insert`, `threads_change_on_move` and `threads_change_on_edit` (its columns are `schema.READ_COLUMNS`) in `mailcrawl/schema.py`. Tests: `tests/test_changed_since.py` | `test_listing_follows_imports_oldest_change_first` failed before the triggers existed (`no such column: change_seq`). Aegis then found a gog reimport that corrects a date left the cursor behind; `test_a_reimport_that_corrects_a_date_is_a_change` failed (0 threads listed) before `threads_change_on_edit` |
| R13 | Derived rows of a thread with an agent-fetch message are unreadable 30 days after its oldest arrival. | Schema: triggers `threads_expiry_on_insert` and `threads_expiry_on_change` stamp `derived_expires_at_ms`. Architecture: `store.connect` purges before returning; `store.derived_expired` is the one check the read-only review reader, the Jev writers and the vector writer ask before reading or storing a thread's rows; `vectors.require_vec` purges vector rows when vectors open. Clock: `clock.now_ms`. Tests: `tests/test_retention.py` | `test_expired_agent_fetch_rows_are_gone_on_the_next_open` failed before the purge existed; the review, battery and rerank tests in the same file failed at `713513b` (Aegis findings); the two vector tests failed before `require_vec` purged and `embed` checked expiry (they skip without sqlite-vec) |
| R14 | A schema change cannot land while a verify drive whose fixtures write raw SQL is broken. | Check: `make check` runs `make drives` (`rules-v0`, `stats-dry-run` and the five wheel scenarios), locally and twice in CI, pinned to the checkout it runs in with its own evidence directory; its error names the evidence and the rerun command | #71, whose intake door broke the wheel fixtures and the `rules-v0` and `stats-dry-run` fixtures in `mailcrawl-verify`; both fail `make drives` at their old content |
| R17 | The unit tests never write the owner's real `~/.config/mailcrawl/config.toml`. | Check: `make test` runs the suite under `scripts/config-guard.sh`, which hashes that file before and after, never writes it, and fails naming the fix and a temp copy of the earlier content (pass `--config` into the test's temp home) | `tests/test_archive_key.py`, `tests/test_changed_since.py` and `tests/test_intake_door.py` at `b2c2948`, which called the CLI with `--home` alone; the thread-read and read-mcp tests did the same before review |
| R16 | Agent fetch reaches Gmail only through Executor's read tools, never a Google endpoint. | Architecture: `mailcrawl/agentfetch.py` is the one module holding an Executor tool path, and the network fence (`inference.EGRESS_EDGES`) lets it start a process but import no network module. Tests: `tests/test_agent_fetch.py` (only `call` with the three read tools; only `agentfetch.py` names a tool) and `tests/test_inference_boundary.py` | A planted `import urllib.request` in `agentfetch.py` fails `test_inference_boundary`; a planted tool path in `search.py` fails `test_only_the_intake_module_reaches_executor` |
| R15 | The MCP server reads and never writes, and serves only search and thread. | Architecture: `mcp.py` opens the archive with `review.open_readonly` (`mode=ro`, `query_only`) and dispatches through a two-entry table; anything else is JSON-RPC -32602. Test: `tests/test_read_mcp.py` (tool list, archive bytes unchanged after calls, a write tool refused) | ISC-22, first written with the server, so no past mistake yet |

## Rules proposed by ADR 0001 and 0002, not enforced yet

| # | Rule | Planned enforcement |
|---|---|---|
| P2 | Derived data built only from agent-fetch messages is deleted after 30 days. | Test with an injected clock that runs expiry and reads the table back |
| P3 | mailcrawl never calls a Google REST endpoint itself; from 1 February 2027, agent fetch for Google Workspace reads through Google's MCP server or `gwscli`, not Executor's REST app (ADR 0001). | Architecture: the intake module talks only to Executor; a boundary test refuses a Google REST host |
| P4 | mailcrawl never stores, reads or logs a provider or Executor credential. | Test: a planted token in config or environment never appears in the archive or output |

A proposed rule moves into Rules once its check exists and has been shown to fail on a planted violation.

## Exceptions

An exception carries a reason, an expiry and a human's approval.

| # | Where | Rule | Reason | Expires | Approved by |
|---|---|---|---|---|---|

## Seen once

Failures seen once. The second time, the failure gets a check and moves up into Rules.

- The GitHub repository description promised more than existed (a "read-only MCP" and "all your Gmail") while the MCP was a later phase. Seen 2026-12-07.

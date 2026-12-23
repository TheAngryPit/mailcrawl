# Importing mail

How `mailcrawl import` reads each export, and the limits on one run. [The spec](SPEC.md) is the behavior contract.

## Choose an account

[Install the CLI](INSTALL.md) and use a different alias for each mailbox. Replace the sample address with the address you exported. The alias `personal` below selects one account.

```bash
mailcrawl --json init --account personal --email ada@example.com
```

By default, the database is `~/.local/share/mailcrawl/personal.db` and the config is `~/.config/mailcrawl/config.toml`. Archive files use mode 0600. Directories MailCrawl creates use 0700. Set `MAILCRAWL_HOME` to move the archive root for subsequent commands, or pass `--home` and `--config` before the subcommand. Changing the archive root alone leaves the config path unchanged.

Choose the command matching your export and replace the example path. Both imports read local files. Check `n_new`, `n_error` and `n_refused` after each run. An unknown layout returns `unsupported_schema`. An unchanged export adds no duplicate messages.

```bash
mailcrawl --json import mbox "$HOME/Downloads/takeout.mbox" --account personal
mailcrawl --json import gog-export --account personal --dir "$HOME/exports/gog"
```

## Find a conversation

```bash
mailcrawl --json search --account personal "contract renewal" --since 1767225600
mailcrawl --json threads --account personal --changed-since 0 --limit 50
```

The search starts on 1 January 2026 UTC. Copy the `gmail_thread_id` from a hit into `mailcrawl --json thread --account personal --id THREAD_ID`. This prints one JSON row per message. Add `--format gmail` for one Gmail-shaped object. For incremental reads, pass the `next` value from `threads` as the next `--changed-since`. This is a local change number, independent of the Gmail sync checkpoint.

## Import a gog export

`import gog-export` reads two layouts.

A directory that contains `export.json` uses the fixture contract `mailcrawl.gog-export.v0`. Those field names belong to the fixture. They are not gog names.

A gog backup plaintext export has no `export.json`. Point `--dir` at the directory you passed to `gog backup export --out`, or at `gmail/<account>` inside it. The index is `gmail/<account>/messages/index.jsonl`. Labels are `gmail/<account>/labels.json`. Each index line names an `.eml` file with a path relative to the `--out` directory. mailcrawl rejects a path that leaves that directory.

```
mailcrawl --json import gog-export --account personal --dir "$HOME/exports/gog" --taxonomy "$HOME/catalogue.json"
```

`--taxonomy` is an optional local override. With no override, mailcrawl uses the default taxonomy in [the spec](SPEC.md) section 4.2. A second import of the same files does not add duplicate messages or label links. If the `.eml` bytes for an existing message id change, the stored row stays and the result counts `n_error`.

A record without an `eml` path is rejected, so a markdown-only export is not imported. `internalDate` is unix milliseconds and is stored as unix seconds. `to` and `cc` are arrays of strings. Header values from the `.eml` file win over the index when both exist. Text attachment parts are searchable. A part with no bytes is `skipped` with reason `no_bytes`. An unknown binary type is `unsupported` and is not indexed as text. Headers outside the allow-list in the spec are dropped.

The native reader matches the gogcli exporter and the synthetic fixture in `testdata/fixtures/gog-export/native/`. A real thehive export was verified on the Mac at commit `32b936c` as a 25-message smoke. See the [multi-year import result](../README.md#status) for the larger test.


## Import a Takeout mbox

`import mbox` reads a Google Takeout mbox one message at a time, so memory follows the largest message and not the file size. It writes through the same code as `import gog-export`. You can start with Takeout and import later gog exports into the same account.

```
mailcrawl --json import mbox "$HOME/Downloads/takeout.mbox" --alias personal --labels "$HOME/labels.json" --taxonomy "$HOME/catalogue.json"
```

`--alias` and `--account` mean the same thing. The key is the Gmail message id in lowercase hex, read from the Takeout headers or the `From` line. A message with no Gmail id is keyed on its `Message-ID`. A message with neither is refused and counted in `n_refused`. A later gog import of the same id keeps the row, refreshes its labels, and replaces the provisional `mbox:` label and thread ids. A separate Takeout test imported 2,055 messages with zero errors. [The spec](SPEC.md) section 4.1 has the rules.

Each import run has aggregate budgets: at the 512 MiB base, 512 MiB read, 256 MiB of new image storage, 64 MiB of extracted text, and 100,000 records. You do not need to size them. The run sizes the four budgets together from the export on disk, at four times its size (the mbox file, or every regular file under the gog export root, which is `--dir` or the folder two levels above `--dir gmail/<account>`), never below 512 MiB and never above 65536 MiB. A 19 GB multi-year mailbox, which needed 65536 by hand, gets 65536. The reply reports the budget used as `max_import_mib`. `--max-import-mib` (1 to 65536, on both commands) sets it yourself and wins over the size. The per-line, per-message, and per-part limits do not change. Because the budget follows the export's size on disk, a budget stops a runaway or hostile input only at four times the bytes you pointed it at. Input, extraction, and record budgets stop the run and roll it back, with the reason in the error. A message whose images would pass the image budget is refused and counted in `n_refused`. A rerun skips messages that are already stored.

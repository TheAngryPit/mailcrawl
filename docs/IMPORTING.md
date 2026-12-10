# Importing mail

How `mailcrawl import` reads each export, and the limits on one run. [The spec](SPEC.md) is the behavior contract.

## Import a gog export

`import gog-export` reads two layouts.

A directory that contains `export.json` uses the fixture contract `mailcrawl.gog-export.v0`. Those field names belong to the fixture. They are not gog names.

A gog backup plaintext export has no `export.json`. Point `--dir` at the directory you passed to `gog backup export --out`, or at `gmail/<account>` inside it. The index is `gmail/<account>/messages/index.jsonl`. Labels are `gmail/<account>/labels.json`. Each index line names an `.eml` file with a path relative to the `--out` directory. mailcrawl rejects a path that leaves that directory.

```
python3 -m mailcrawl --json import gog-export --account thehive --dir <export> --taxonomy <catalogue.json>
```

`--taxonomy` is an optional local override. With no override, mailcrawl uses the default taxonomy in [the spec](SPEC.md) section 4.2. A second import of the same files does not add duplicate messages or label links. If the `.eml` bytes for an existing message id change, the stored row stays and the result counts `n_error`.

A record without an `eml` path is rejected, so a markdown-only export is not imported. `internalDate` is unix milliseconds and is stored as unix seconds. `to` and `cc` are arrays of strings. Header values from the `.eml` file win over the index when both exist. Text attachment parts are searchable. A part with no bytes is `skipped` with reason `no_bytes`. An unknown binary type is `unsupported` and is not indexed as text. Headers outside the allow-list in the spec are dropped.

The native reader matches the gogcli exporter and the synthetic fixture in `testdata/fixtures/gog-export/native/`. A real thehive export was verified on the Mac at commit `32b936c` as a 25-message smoke. A full mailbox import is not this revision.


## Import a Takeout mbox

`import mbox` reads a Google Takeout mbox one message at a time, so memory follows the largest message and not the file size. It writes through the same code as `import gog-export`. The plan is one large Takeout archive first, then incremental gog imports.

```
python3 -m mailcrawl --json import mbox <file> --alias personal [--labels <labels.json>] [--taxonomy <catalogue.json>]
```

`--alias` and `--account` mean the same thing. The key is the Gmail message id in lowercase hex, read from the Takeout headers or the `From` line. A message with no Gmail id is keyed on its `Message-ID`. A message with neither is refused and counted in `n_refused`. A later gog import of the same id keeps the row, refreshes its labels, and replaces the provisional `mbox:` label and thread ids. The Takeout reader has imported one real 2,055-message Takeout with 0 errors, so it is verified on real mail but not yet on a full multi-year mailbox. [The spec](SPEC.md) section 4.1 has the rules.

Each import run has aggregate budgets of 512 MiB read, 256 MiB of new image storage, 64 MiB of extracted text, and 100,000 records. A Takeout file over 512 MiB needs `--max-import-mib`, which scales the four budgets together. For example, `--max-import-mib 4096` suits a 3 GiB file, and a 19 GB multi-year mailbox needed `--max-import-mib 65536`, the maximum. It takes 1 to 65536 and `import gog-export` accepts it too. The per-line, per-message, and per-part limits do not change. Input, extraction, and record budgets stop the run and roll it back, with the reason in the error. A message whose images would pass the image budget is refused and counted in `n_refused`. A rerun skips messages that are already stored.

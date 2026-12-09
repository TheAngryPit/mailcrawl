# Knowledge gmail-normalize message rows

`knowledge-gmail-normalize-4db56b1.jsonl` is the exact output of OpenClaw Knowledge's
`gmail-normalize.mjs messages --account owner@example.com` on that script's own test thread
(the `contract` object in `extensions/knowledge/src/gmail-scripts.test.ts`, with its `acme.example` addresses
rewritten to `example.com`, as this repository requires), at
`openclaw/openclaw` commit `4db56b1021bcc7db6e78621ed8a50e0bdc99156c`, path
`extensions/knowledge/skills/knowledge-source-ingest/scripts/gmail-normalize.mjs` (MIT).

`mailcrawl thread` must write the same rows, byte for byte in value and hash, for the same thread.
`tests/test_thread_read.py` rebuilds that thread in an archive and compares.

To refresh it against a newer upstream commit, run that script on the same thread and replace the file and this note.

`knowledge-4db56b1/` holds that script and `source-manifest.mjs` from the same commit, copied with the upstream `LICENSE`; the only change is the two addresses in one code comment of `gmail-normalize.mjs`, rewritten to `example.com` as this repository requires. `tests/test_knowledge_reader.py` runs them on `mailcrawl thread --format gmail` output, through `scripts/knowledge/mailcrawl-read.mjs`, and holds the rows to `mailcrawl thread`. Refresh them together with the rows above.

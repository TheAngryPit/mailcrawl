# Synthetic PST import on Apple silicon

In the source checkout, set `MAILCRAWL_PST_FIXTURES` to the absolute path
of the approved synthetic fixture directory and `MAILCRAWL_MLX_MODEL` to the
verified model directory. Run `./build-native.sh --ci` to build the reader
in the disposable lab and check import, replay, search and refusal. Without
the fixture directory the suite reports the missing PST proof.

The CLI reads both archive layouts in Blood. Run
`python3 verify-pst.py "$bin/mailcrawl" "$fixtures"` directly. For an independent
comparison, build the reference reader outside the binary directory with
`python3 ../pst-native/build.py "$lab/oracle/pst" "$fixtures"` and run
`python3 verify-pst-parity.py "$bin/mailcrawl" "$lab/oracle/pst" "$fixtures"`.
This compares the projection bytes, original file, attachment chunks and replay.
The full comparison requires the [62 files in corpus v1](pst-corpus-v1.sha256).
The harness creates and removes its own private test archive.

## When the reader comparison is complete

The reference is the sandboxed libpff projection for the approved synthetic
files. The public Python CLI has no PST importer to compare against.

| Check | Passing result |
| --- | --- |
| Corpus v1 | Every named file matches its digest, including all refusal cases. |
| Streamed SQLite v2 | 44 imports match the reference, original bytes and attachment chunks. |
| Inline SQLite v1 | 43 imports match the reference and original bytes. The 128 MiB case exceeds the inline size limit and must fail. |
| Both layouts | Replays leave the database unchanged, search matches expected messages and 18 malformed or unsupported files leave the database unchanged. |

Run the full comparison with assertions enabled. A missing group fails the
run. New capabilities can have their own acceptance tests without changing
what a passing corpus v1 result means.

The v3 scale test below is separate. Its five stored fields cannot establish
that large archives preserve recipients, attachments or rich bodies.

## Import a new synthetic PST into a disposable account

Use `mailcrawl pst archive LAB_DB_DIR INPUT.pst` for the regular archive
experiment. The other command, `pst import`, still requires pinned files
and writes its own `pst.sqlite`. Both are lab-only.

Create a private directory under `/private/tmp/mailcrawl-p10.XXXXXXXX`
and initialize the account with `--home "$lab/db" --config "$lab/settings.toml"
init --account pstlab --email pstlab@example.com`. Pass `"$lab/db"` as
`LAB_DB_DIR`. The reader verifies the account identity and requires a
private regular file in the same lab. It accepts previously unseen bytes
within the supported formats. Use only generated data. The reader cannot
determine whether the contents of a file are synthetic.

### Acceptance checks

| Stage | What the verifier exercises |
| --- | --- |
| P1 | A new seed changes the source and attachment hashes. The pinned command refuses the new file. The archive command reads it and rejects a symlink and a truncated copy. |
| P2 | 4,101 messages across ten child folders, with To, CC, BCC, HTML, plain text and 130 distinct 8 MiB attachments. The CLI must stay below 256 MiB peak RSS. |
| P3 | Initialize schema 18, import an MBOX control and a small PST, kill the large import during a WAL write, reopen, check rollback and retry. Compare stored data, search both sources, verify replay and reject a damaged stored attachment. |

Run these commands from this directory using the pinned ost2pst checkout
below, a new fixture directory and the absolute path to the native binary.
Reserve several GiB for disposable files. The generator builds the PST in
memory and runs separately from the reader measurement.

```sh
export PYTHONPATH="$ost2pst"
python3 -B ../pst-native/generate-mixed.py "$fixtures/small.pst" --profile small --seed cedar
python3 -B ../pst-native/generate-mixed.py "$fixtures/mixed.pst" --profile large --seed hazel
python3 -B verify-pst-archive.py "$bin/mailcrawl" "$fixtures"
```

The separate corpus v1 comparison also imports the 44 valid files through
the regular archive. It compares messages by path and attachment bytes by
their per-message offsets because the archive reads in node order and
libpff walks folders. The new path accepts both 4,097-node boundary cases
and rejects the other 16 invalid or unsupported files.

### Storage and limits

The archive command snapshots the input and processes one top-level
message with its embedded children at a time. It keeps a slot counter for
each parent folder. It accepts up to 16 GiB of input. The combined
payload budget is 1 GiB for inputs up to 1 GiB, 4 GiB for inputs up to
4 GiB and 16 GiB for larger inputs. Other limits are 100,000 folders, two million message
records and two million attachment records. Each message tree has a 16 MiB
JSON limit. The property, table and nesting limits below still apply.
These are refusal limits, not performance results for every combination.

Allow room for the original, snapshot, temporary attachment data, database
and write-ahead log. The limits do not reserve disk space.

A single transaction stores messages, attachment metadata, both search
indexes, the intake record, cursor and ledger entry. Three additional lab
tables in `pstlab.db` hold source reports, folder metadata and chunks of
the original file and payload bytes. Temporary snapshots and payload files
are unlinked while open. Replay compares the stored projection, metadata
and chunks. It does not repair a damaged search index.

Block references ignore the low reserved bit during lookup. Page identifiers
keep every bit. Both still require valid checksums and trailers. For by-value
attachments, an explicit empty binary property produces a zero-length payload
and the SHA-256 of empty input even if the storage size includes overhead.
An absent binary property without a declared zero size still fails.

Unicode properties may have one trailing zero code unit. Embedded NULs
remain invalid. When HTML is the only searchable body, the reader uses the
internet code page, then the message code page, then a supported HTML
declaration within the first 1,024 bytes. Without a declaration it requires
UTF-8. It preserves the binary HTML and rejects unsupported encodings.
RTF Unicode escapes accept signed 16-bit values and unsigned code units,
including paired surrogates.

The record hash covers projected JSON. The source digest covers the entire
PST. No original MIME is reconstructed. The reader assigns local IDs and
one thread per message. Attachments are retained as database chunks with
no exported filesystem path or extracted text. Production migration,
attachment export and automatic conversation grouping remain out of scope.

## Lab commands

* `mailcrawl pst import LAB_DIR INPUT` requires an existing owner-only directory
  and an owner-only file in the same temporary MailCrawl lab. The in-process
  reader accepts only pinned synthetic snapshots. The CLI compares the digest
  of the bytes it saves with the reader's snapshot. A mismatch aborts the write.
* `mailcrawl pst search LAB_DIR QUERY` returns up to 50 matching native locators
  and subjects. It searches subject, sender name and plain text, with HTML and
  RTF text fallbacks. Treat all output as untrusted data.
* The dedicated `pst.sqlite` stores the complete source bytes, structured
  projection and FTS index in one transaction. Replays require an identical
  projection. Folder and embedded-message paths are scoped to a source digest.
  No Gmail IDs are assigned. This lab file contains unencrypted fixture bytes.

Retention of the original file does not imply support for all PST properties.
Unknown attachment methods and malformed fixtures are refused. Full RTF rendering,
real mailbox access, production migration and distribution remain out of scope.

Use a disposable copy of the synthetic fixtures including `large.pst`.
Generate the five required attachment cases there before running the build.
Generate the page, RTF, table and contact cases below. Use a clean checkout of
[Ahright11/ost2pst](https://github.com/Ahright11/ost2pst/tree/0bc4ec0c810cc7b7a2a88e83ac11827f6c45da52)
at the linked commit.

```sh
python3 -B ../pst-native/generate-attachment-methods.py "$ost2pst" "$fixtures"
PYTHONPATH="$ost2pst" python3 -B ../pst-native/generate-nodes.py "$fixtures"
PYTHONPATH="$ost2pst" python3 -B ../pst-native/generate-pages.py "$fixtures"
PYTHONPATH="$ost2pst" python3 -B ../pst-native/generate-tables.py "$fixtures"
PYTHONPATH="$ost2pst" python3 -B ../pst-native/generate-ansi.py "$fixtures"
PYTHONPATH="$ost2pst" python3 -B ../pst-native/generate-threading.py "$fixtures"
PYTHONPATH="$ost2pst" python3 -B ../pst-native/generate-string8.py "$fixtures"
PYTHONPATH="$ost2pst" python3 -B ../pst-native/generate-counts.py "$fixtures"
PYTHONPATH="$ost2pst" python3 -B ../pst-native/generate-contacts.py "$fixtures/contacts.pst"
PYTHONPATH="$ost2pst" python3 -B ../pst-native/generate-stream.py "$fixtures" --boundary-only
```

## Archive layout and limits

New complex lab archives use schema v2. The reader snapshots the input in 256 KiB
blocks and returns attachment offsets, sizes and hashes in JSON. The CLI
copies the original and the private payload file into separate sequences of
SQLite rows of at most 256 KiB. It verifies hashes during the copy. Replay
compares both sequences and the projection. Existing v1 databases retain
inline Base64, the original BLOB and the 40,000,000-byte input limit.
They remain searchable and writable without migration. Older binaries
cannot open v2 databases.

The stream path caps the input and combined payload bytes separately at
1 GiB and the completed JSON at 16 MiB. Metadata still uses memory.
Blood traverses subnode trees and checks each XBLOCK and XXBLOCK length
before accepting the import. External attachment data goes directly to a
private payload file. Reference paths remain text. OLE objects remain opaque.
The reader also accepts two pinned unencrypted ANSI samples. The v14 and
v15 files from `generate-ansi.py` each contain 35 messages and a 20 KiB
attachment across three blocks. Both node and block indexes have multiple
leaves. The verifier compares both SQLite layouts with libpff and checks
search and replay. A damaged page, a bad attachment block CRC and a v16
header with a valid checksum must leave both databases unchanged. These
fixtures exercise the ANSI container with Unicode string properties.
They do not establish coverage of arbitrary legacy character sets.

The reader supports the pinned Unicode v23 samples, including permuted blocks,
multi-page property heaps, recipient rows, HTML, MELA, LZFu and embedded messages
up to eight levels deep. The complex profile allows up to 4,096 folder nodes and 4,096 top-level
message nodes separately, with up to 1,024 attachments per message. Property IDs select the original
heap page and allocation. Property trees support up to seven index levels.
Each property heap and each external text or rich body value is limited to
8 MiB. Recipient and attachment tables use the same 8 MiB heap limit. The
reader follows page references for table headers, row indexes and strings.
External row matrices are limited to 16 MiB. Rows keep their physical order
and cannot straddle blocks. The table reader accepts up to 100,000 rows.
The lower per-message limit applies to attachments.

The complex reader preserves three optional message properties in the
stored JSON. `rfc822_message_id` (0x1035), `in_reply_to` (0x1042) and
`references_hdr` (0x1039) keep their original text and reference order.
Missing values add no keys, so older samples replay byte for byte. The
reader does not infer links from subjects or raw transport headers.
These fields do not change the search index or group messages into threads.

The complex reader uses PidTagMessageCodepage (0x3FFD) from the property
context for String8. Recipient rows use the message code page. Supported IDs
are 874, 932, 936, 949, 950, 1250 through 1258 and 65001 (UTF-8). A final
NUL is optional. Embedded NULs and undeclared or unknown code pages cause
refusal during decoding. The reader checks UTF-8 directly and retains the
strict Windows-1252 mapping. For the other encodings it uses the same ICU
library as MIME and requires byte-for-byte re-encoding. This can reject
valid alternate byte sequences that map to the same character.

`generate-string8.py` creates 15 valid files and two refusal cases. The
verifier compares the decoded fields and full projections with libpff and
searches subject, body and sender in both SQLite layouts. The mixed Windows-1252
case also checks the Unicode address, recipient name and attachment names.
A truncated CP932 sequence and an unknown code page must leave both archives
unchanged.

`generate-counts.py` creates one synthetic message per PST. The verifier
compares 256, 257, 512 and 1,024 attachments with libpff in v1 and v2. Each
part has a distinct filename and a 12-byte payload. Larger cases spread the
attachment subnodes across multiple leaves. The 1,025 case must fail without
changing either database. These cases exercise attachment counts. Use the
separate streaming checks below for large payloads.

`generate-nodes.py` creates six required synthetic archives. The first pair
has 65 folders, 64 attachments and either 4,031 or 4,032 messages. The other
pairs exercise the separate folder and message limits. The verifier compares
both SQLite layouts with libpff at the limits and checks that one extra
folder or message leaves the archive unchanged.

`generate-tables.py` creates four synthetic PSTs. One uses inline matrices
with 128 recipients and 128 attachments. Another uses external matrices with
512 recipients and 224 attachments, a multi-level row index and nonzero
padding between blocks. The verifier compares both archive layouts with
libpff and checks every recipient field and attachment payload. Two damaged
files point the respective table headers at absent pages. Both imports must
fail without changing the SQLite file.

The LZFu reader checks the compressed CRC and the declared output length
before indexing. Decoded RTF is capped at 16 MiB. The projection retains the
packed and decoded bytes. The comparison allows one extra terminal NUL from
libpff only when it falls outside the declared length. Search handles nested
formatting, Unicode escapes and consecutive hexadecimal escapes under
the group's declared ANSI code page. It defaults to Windows-1252, restores
the previous setting on group exit and skips font tables, hidden groups and
field instructions. Binary RTF, unsupported code pages and incomplete visible
multibyte escapes are refused when RTF text extraction is needed.

The nine files from `generate-pages.py` exercise six imports and three refusals.
They include searchable Japanese text in compressed RTF and a truncated variant.
The comparison requires the entire set. It verifies that a corrupt CRC or invalid heap
reference leaves the existing SQLite archive unchanged.

The [libpff patch](../pst-native/stream.patch) is only for the comparison
reader, which runs under the fixture sandbox. The CLI no longer starts a
sandboxed helper. Keep this experiment restricted to the pinned inputs.

The separate `native-pst` GitHub workflow builds the sandboxed reader on
macOS when reader files change. It generates the contacts fixture from the
pinned generator and checks recipient rows, headers, attachment contents
and refusal when the file is outside the sandbox grant. It runs the
reader checks `--contacts-only`, `--formats-only` and `--boundary-only`.
The last case checks a 128 MiB attachment plus four bytes with a distinct
marker every 8 KiB. The complete CLI suite runs on a
trusted Mac with the private dependencies and synthetic corpus.

## Reproduce the scale check

Use the pinned checkout above. Reserve several GiB for generation, scratch
and the database. The Python generator builds fixtures in memory outside
the measured CLI process. Generate before running the native suite, or
test a relocated build directly.

```sh
PYTHONPATH="$ost2pst" python3 -B ../pst-native/generate-stream.py "$fixtures"
python3 -B verify-pst-stream.py "$bin/mailcrawl" "$fixtures"
```

The test measures first import and replay with macOS `/usr/bin/time -lp`.
It checks a single 512 MiB attachment plus four bytes, corrupts a stored
chunk near the end and requires replay to fail without writing. It also
compares every chunk and digest, checks search and integrity, injects a
write failure and checks that the database stays byte-identical. To compare
against v1, run the previous and current CLI on the same `large.pst` in
separate fresh private directories and compare reports and recovered bytes.

## Small messages at scale (Blood, schema v3)

Use a fresh lab directory for these five pinned synthetic files. The CLI
selects a candidate by size and checks the SHA-256 of a private snapshot
before decoding it. A v3 archive accepts multiple sources from this set.
Keep the complex fixtures in separate v1 or v2 archives. There is no migration
or fallback between the two layouts. Older binaries cannot open v3.

Blood reads the node and block trees of unencrypted Unicode v23 files,
checks page and block trailers and decodes single-block message heaps.
It indexes the UTF-16 subject and plain body, preserving the folder and
message IDs. Folder counts include the root. The path is the folder ID and
zero-based slot within that folder. This profile excludes message subnodes,
attachments, sender fields, rich text and general Outlook files.

The reader keeps a 256 KiB read window, one block-tree leaf and a counter
per message folder. It flushes metadata after 1,024 rows or when the batch
reaches 1 MiB. SQLite stores each batch under its source and first ordinal,
with the original in 256 KiB chunks. One transaction covers all batches,
locators and FTS rows for a source. Replay reads the entire input again
and compares the chunks, metadata and indexed fields without reinserting.
Reserve disk for the snapshot, archive and transaction journal.

Use the clean ost2pst revision linked above and an empty fixture directory.
The generator runs separately from the timed import. For a quick run,
generate only the first three sizes and pass `--small` to the verifier.

```sh
for count in 100 10000 50000 1000000 2000000; do
    python3 -B ../pst-native/generate-million.py "$ost2pst" "$fixtures/$count.pst" "$count"
done
python3 -B verify-pst-million.py "$bin/mailcrawl" "$fixtures"
```

Alternatively set `MAILCRAWL_PST_MILLION_FIXTURES` to the absolute fixture
directory for `./build-native.sh --ci`. This opt-in check runs before the
optional libpff build. It checks Unicode search, both scale imports, source
bytes, replay, cross-source ID collisions and a failure after the first batch.
For each generated message the verifier checks the folder ID, message ID,
locator, subject and body in both the stored JSON batch and the search index
against the expected values for its ordinal.

## Linked PST storage in a disposable lab

Use a fresh, private `pstlab` account as above. Keep the immutable source
under the same lab root. These commands do not migrate an existing archive.
Choose one layout per account. Use `pst archive` for a self-contained copy.

```sh
"$bin/mailcrawl" pst compact "$lab/compact" "$lab/small.pst"
"$bin/mailcrawl" pst record "$lab/compact" "$msg_pk"
"$bin/mailcrawl" pst attachment "$lab/compact" "$lab/small.pst" "$att_pk" "$lab/result.bin"
```

Use the SQLite keys from `messages.msg_pk` and `attachments.att_pk`. Search
uses the existing indexed columns. In compact mode `messages.raw_json` is a
locator. Consumers that need the original JSON must use `pst record`, which
checks its length and SHA-256. Each `pst_records.content` blob starts with
`PST1` and a codec byte (0 for plain UTF-8, 1 for Zstandard when smaller).
Decoded records are limited to 16 MiB.

Import still reads and hashes the binary attachments. It retains neither
a source copy in `pst_chunks` nor extracted binaries. Count the retained PST
when measuring disk use. Losing that file prevents further extraction.
Extraction checks the requested payload against its indexed size and hash
without hashing the entire archive again. The destination must be a new
file directly under the lab root. Embedded messages and external references
are not downloadable binaries. No links are fetched.

Run the native properties and delivery model from this package, then
compare the two layouts with the synthetic cedar fixture generated above.

```sh
blood --frozen test --engine native --guard -k 'PST compact' --timeout 120
python3 -B verify-pst-compact.py "$bin/mailcrawl" "$fixtures/small.pst"
```

The finite model covers all combinations of five checks before publication.
It does not model filesystem scheduling or the PST parser.

## MCR1 reversible archive (experimental)

Use a fresh private lab as for compact storage. Keep the account database
and its sibling directory `mcr1/` together. The database holds the ordered
block maps, compressed records and search index. The block directory stores
the source bytes. Only the two together form the archive. Keep independent
backups. Compression provides no encryption or authentication.

```sh
"$bin/mailcrawl" pst pack "$lab/db" "$lab/small.pst"
"$bin/mailcrawl" pst restore "$lab/db" "$sha256" "$lab/copy.pst"
"$bin/mailcrawl" pst extract "$lab/db" "$att_pk" "$lab/part.bin"
"$bin/mailcrawl" pst add "$lab/db" "$lab/sample.eml"
"$bin/mailcrawl" pst sync "$lab/db" 3
```

Use the digest returned by pack or add for restore. Compare the output
against the source independently. Extract reads the required PST ranges
from the block store, validates the requested attachment and publishes it
to a new destination. Neither operation needs the input file. Record and
search use the same commands as compact storage.

Each source maps to ordered 256 KiB blocks with a potentially shorter
last block. A block file is named by the SHA-256 of its full frame.
The prefix is ASCII MCR1 followed by byte 0 for literal data or byte 1 for
one Zstandard frame when smaller. The manifest contains concatenated
64-character lowercase hex names and their checksum. Exact frame matches
share storage. Different offsets, MIME encodings and metadata can prevent
two copies of an attachment from sharing blocks. A failed operation can
leave unreferenced blocks for reuse. Removing them requires a separate
reachability check.

The local incremental feed uses an immutable sequence of private EML files
with Message-ID headers in `$lab/db/incoming/1.eml`, `2.eml`, and so on.
Publish each complete file before announcing its sequence number. Supply
the last available number to sync, at most 500 entries ahead of the saved
position. Each indexed message and its position commit together. A gap
stops processing. Fill the gap and retry the same number. Already committed
files need not be present. Never reuse a sequence number for new bytes.
The add command accepts one file without advancing this cursor. Identical
EML bytes share an identity. A changed message with the same Message-ID
gets a separate record. This local feed is independent of Gmail sync and
does not reconcile messages across PST and Gmail. Extract serves PST
attachments. Restore the complete EML for other MIME parts.

Run the fixture check after the full native suite using the synthetic
cedar file generated above.

```sh
python3 -B verify-raw.py "$bin/mailcrawl" "$fixtures/small.pst"
```

## Incremental Gmail in an MCR1 lab

Start with a fresh `pstlab` account and run `pst pack` first. The ordinary
`sync` command detects this layout and uses its block store. The existing
Executor boundary still requires a private lab home and an adapter inside
that lab. Do not copy credentials into it. No job is scheduled.

Gmail uses its own checkpoint bound to the Executor account and namespace.
The local `pst sync` sequence is independent. Use an inclusive Unix
`--since` on first sync and an exclusive `--until` to bound the window.
The reader checks the overlapping window, fetches only missing Gmail IDs
and verifies the indexed Gmail blocks for this window before advancing.
A failed checkpoint can be retried after correcting the cause.

The `mcr_gmail` table associates each Gmail row with a digest in `mcr1`.
Use `pst restore LAB_DIR DIGEST NEW_PATH` to recover it. The eml kind
contains exact RAW bytes. The gmail-record kind holds the canonical
FULL_CONTENT JSON returned through the adapter, which may contain only
attachment metadata. This cannot recreate omitted MIME bytes. The
`mcr1:` reference is not a filesystem path. Use incremental sync in place
of fetch. Forget is unavailable for this experimental Gmail layout because
its deletion logic cannot account for shared objects.

Lexical search prefers the Gmail hit when both entries match the filters
and there is one candidate on each side with a matching Internet Message-ID,
normalized sender address, subject and body. Bodies normalize CRLF to LF.
When plain PST text is absent, the reader verifies the stored record and
extracts its HTML or RTF text again before comparing. Cleaned search
snippets never establish identity. Missing or ambiguous identifiers,
attachments, long bodies and mismatches
remain separate. Later conflicting Gmail IDs or PST imports invalidate the
link. Both original rows, their thread identities and their source bytes
remain available. This is a search projection, not a merge of histories.
Vector and hybrid search group linked pairs after filtering and selecting
the representative message for each thread. When both messages appear,
the Gmail record takes the best rank from each retrieval method. Each
method contributes at most once to the fused score. If a filter removes
the Gmail hit, the PST hit remains eligible. The vector lookup requests
up to twice the requested count, capped at 4,096. Filtering or the cap
can still leave fewer than the requested number of vector hits. Lexical
hits remain independent of this limit. Thread listings, counts and stored
embeddings retain both histories.

The integration fixture uses deterministic fake embeddings and the real
SQLite vector extension. It checks grouping and filtering, not the quality
of any embedding model.

Run from this package with the pinned generator on PYTHONPATH. The verifier
uses only a local read-only Executor double and generated mail.

```sh
python3 -B ../pst-native/generate-mixed.py "$fixtures/linked.pst" --profile small --seed cedar --gmail-ids
python3 -B ../pst-native/generate-mixed.py "$fixtures/second.pst" --profile small --seed hazel --gmail-ids
python3 -B verify-mcr-gmail.py "$bin/mailcrawl" "$fixtures/linked.pst" "$fixtures/second.pst"
```

## MCR2 inside a private profile

For a durable account pass its database path to `pst pack`, for example
`bin/mailcrawl pst pack "$root/archive/personal.db" "$root/sample.pst"`.
The input belongs inside the same private root. New PST records enter the
account MCR2 store as the parser yields them. Search uses the existing
message index across PST, MBOX and Executor mail. The MCR1 block files
remain necessary for deferred PST extraction. See
[the private transfer rehearsal](PRIVATE-CANDIDATE.md#rehearse-a-transfer-from-python)
for recovery, attachment handles and the synthetic end-to-end check.

## Standalone MCR2 content storage experiment

Use a private disposable lab as above. MCR2 writes a separate
`mcr2.sqlite`. It does not change the active search index or Gmail sync.
Keep the source PST or its MCR1 image for exact container restoration.
MCR2 restores imported records, MIME messages and individual binary files.
It does not rebuild a PST file from those logical objects.

```sh
python3 -B verify-mcr2.py "$bin/mailcrawl"
"$bin/mailcrawl" pst mcr2-pst "$lab/db" "$record_count"
"$bin/mailcrawl" pst mcr2-eml "$lab/db" "$count" "$offset"
"$bin/mailcrawl" pst mcr2-attachments "$lab/db" "$count" "$offset"
"$bin/mailcrawl" pst mcr2-restore "$lab/db" "$sha256" "$lab/recovered"
```

The first command after verification reads the first N verified records
in primary key order from the existing private pstlab database. Attachment
payloads require a separate import. Use `pst attachment` or `pst extract`
to materialize them first. Put numbered files under `db/mime` or
`db/attachment` starting at offset (default zero). Input paths must be
private regular files. Each ordinal is immutable within its source.
Use fresh ordinals for subsequent batches. Each call commits a single
transaction. The maximum item size is 64 MiB. Keep batches small enough
for the available journal space.

Look up item SHA-256 values by source in `origins`. Multiple origins may
refer to one item. The ordered parts preserve envelope bytes and regular
Base64 wrapping. Identical decoded bytes share 256 KiB chunks, including
with separately imported binary files. The splitter uses byte delimiters
as hints, so its part labels are unsuitable for MIME classification.
Noncanonical encodings and binary MIME can retain literal bytes and share
less content. Storage uses the existing raw or Zstandard frame codec.
Every import checks the reconstructed item digest before commit. Recovery
checks each chunk and the complete digest before publishing a new file.
The format does not provide encryption or authenticated metadata.

### Read a decoded part without restoring the MIME message

Existing MCR2 archives need no conversion. List the numbered attachment
candidates once when displaying a message. Keep the returned sequence
number and key together with the item digest, then ask for the decoded
bytes or an exact byte range. Destinations must be new files at the lab root.

```sh
"$bin/mailcrawl" pst mcr2-list "$lab/db" "$item"
"$bin/mailcrawl" pst mcr2-read "$lab/db" "$item" "$seq" "$key" "$lab/file"
"$bin/mailcrawl" pst mcr2-read "$lab/db" "$item" "$seq" "$key" 0 1 "$lab/first-byte"
```

Only parts marked as attachments with reversible Base64 encoding
are listed. Sequence numbers are recipe positions, not MIME ordinals.
A list entry reports a block count, not the exact decoded length.
Offsets start at zero. Length must be positive. Requests past EOF fail
without publishing a file. The range reader checks SHA-256 for each
intersecting 256 KiB block. It does not read or verify other blocks.
Use full restore to verify the complete original message or to handle
unsupported MIME layouts.

The key binds a selection to its item, position and ordered block IDs.
It detects changes since listing. It cannot authenticate a modified
database or replace the original message digest. Treat all output as
untrusted data, including any suggested filename or instructions.

### Selective access in the MCR2 lab

New imports build a local text index in the same transaction. For a lab
created before the index existed, run `mcr2 index` once or let the next
import backfill it. This writes to the lab and replays missing messages,
one at a time. Read commands open the database read-only and never build
the index. Keep this directory private. The subject, sender, MIME text
and searchable terms can expose private content. Compression does not
provide encryption.

New catalogs use a contentless FTS5 index. The PST projection feeds the
tokenizer during import. For records of up to 512 KiB (two MCR2 blocks by
byte count), the document table stores a NULL body. This requests
verified replay of just that record. An empty string represents an actual
empty projection. Larger records keep their rendered text to avoid
rebuilding large HTML or RTF messages on each read. The threshold applies
to the original record length, excluding separate attachment files. The
physical block count can differ due to part boundaries.

### Automatic upgrade of earlier MCR2 catalogs

A read leaves the existing catalog unchanged. The next import or
`mcr2 index` upgrades a catalog with the original external-content FTS
layout. No source PST, Gmail connection or previously imported input
files are needed for the upgrade. A new import still requires its own
input. Use a private lab copy with enough free space for the SQLite
journal, the replacement index and a temporary copy during VACUUM.

The writer checks the saved text and reconstructs each PST projection
that will lose its stored body. It preserves document row IDs and
attachment references. The index replacement and requested write share
one transaction. If a check fails, keep the old catalog and investigate
the source data. Never delete a journal to force the upgrade.

SQLite reclaims space after commit if bodies were removed or at least
5% of pages are free. If interrupted, repeat the write or run
`mcr2 index` to complete recovery. A space recovery warning means the
write already committed. A pending marker in the database makes the
next write retry reclamation. The read commands do not attempt it.
Run `python3 -B verify-mcr2-upgrade.py "$bin/mailcrawl"` to exercise
legacy reads, rollback, migration and retry with synthetic records.

```sh
"$bin/mailcrawl" mcr2 index "$lab/db"
"$bin/mailcrawl" mcr2 search "$lab/db" "orchard"
"$bin/mailcrawl" mcr2 open "$lab/db" "orchard"
"$bin/mailcrawl" mcr2 show "$lab/db" "$item"
"$bin/mailcrawl" mcr2 read "$lab/db" "$item" "$seq" "$key" 0 4096 "$lab/preview"
"$bin/mailcrawl" mcr2 file "$lab/db" "$item" "$seq" "$digest" "$lab/attachment.bin"
```

Search returns up to 50 hits ranked by relevance with ties in row ID
order. Each hit includes item ID, subject and sender. Open returns the
message only for a single hit with zero unavailable projections.
Otherwise it returns the search result. Unavailable counts unsupported
records, which remain restorable. The index covers projected text within
parser limits. It does not search attachment payloads or promise complete
original formatting. Show checks the projection checksum and returns the
message and attachment references. MIME reads use the stored text without
loading attachments. For a deferred PST entry, show verifies the original
record and derives its body again. A missing or damaged record fails that
read, while search can still return its header. Use restore for
byte-exact originals.

Use a MIME entry from `attachments` with read. Omit both offset and count
to retrieve the whole part. For a PST entry from `pst_files`, pass its
sequence and digest to file. A non-null nested item indicates that the
payload is stored in MCR2. Otherwise file requires the matching pstlab
database and MCR1 block store in this lab. It checks the source record
and attachment, extracts only the requested file and verifies its size
and digest before publication. A missing source fails the request. The
text index alone is insufficient to recover attachments.

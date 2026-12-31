# MailCrawl in Blood

Keyword search works without a model. For optional search by meaning use [the setup command](packaging/README.md#private-homebrew-onboarding).

See [the private candidate guide](PRIVATE-CANDIDATE.md) for durable profiles, validation and distribution limits.

Build and exercise the macOS executable on synthetic data. The application and its inference worker are written in Blood. They use SQLite, sqlite-vec, MLX and system libraries through direct bindings. Keep the Metal resource bundle beside the binary.

## Build and verify

Use Apple silicon, Xcode 27 with the Metal tools, Blood 0.0.26, curl and Git. The first build fetches public dependencies. The manifest and lockfile pin both modules to the same [public CrawlKit revision](https://github.com/TheAngryPit/crawlkit-blood-edition/tree/a494ca49b2be9c69ba501cfa4326007be95f2612). Tested with SQLite 3.55.0. Apple SQLite 3.54.0 returned SQLITE_CANTOPEN for a read-only copy of a WAL database without its sidecar files.

Run this in the directory containing this guide.

```sh
./build-native.sh
```

The build creates a new private lab. It checks the package lock and the bundled sqlite-vec checksum, builds Apple's Cmlx target and links the release executable. By default it checks out mlx-swift 0.33.1. Set `MLX_SOURCE` to a matching local checkout with both submodules to supply the pinned Git objects. The build extracts the pinned trees and ignores uncommitted changes. SQLite 3.55.0 is compiled from the verified source archive for macOS 15.0. To use an offline copy, set `MAILCRAWL_SQLITE_ARCHIVE` to the absolute path of sqlite-autoconf-3550000.tar.gz.

Blood 0.0.26 treats only the root package as an executable. The shared
`inference-native` library supplies the model and image workers to both
`mailcrawl` and the standalone lab tool in `inference-cli`. The build links
both programs. The distributable archive still contains only MailCrawl and
its Metal resource bundle.

The build runs `./verify-ownership.sh` after fetching dependencies. These compile checks reject dropping a standalone SQLite cursor, closing it twice, reading after close or forging its handle. They also cover the pending vector stream and cached reads. A cached reader borrows the connection for the callback. It cannot escape the callback or reenter the same connection. Early returns and errors release the reader before the next query. You can repeat the checks independently with the locked packages available locally.

The script runs the native tests in development and release modes and under ASan, UBSan and TSan. It checks dynamic linkage and runs a synthetic import, replay, classification, embedding, search, decision, undo, upgrade rehearsal and retention preview. These checks use the deterministic test embedder. To repeat the CLI probe separately, pass the printed absolute binary path to `./verify-native.sh`.

## Try a new archive

Set `binary` to the verified executable printed by the build. Use a fresh private lab for each run.

```sh
umask 077
lab=$(mktemp -d /private/tmp/mailcrawl-p10.XXXXXXXX)
mkdir "$lab/home"
export HOME="$lab/home"
"$binary" --json --home "$lab/db" --config "$lab/settings.toml" init --account personal --email owner@example.com
"$binary" --json --home "$lab/db" --config "$lab/settings.toml" stats --account personal
```

Import a synthetic Takeout file under the same lab root with `import mbox "$lab/demo.mbox" --export-attachments`. Pass `--json --home "$lab/db" --config "$lab/settings.toml" --account personal` to each command. Use a private regular file under the same lab root. The importer accepts localized labels, multipart MIME, nested messages, text and image attachments. It runs PDF extraction in a time-limited child of this executable. Extraction failures are recorded in the archive. A per-message size violation refuses that record. Crossing the aggregate budget rolls back the batch.

Repeating an eligible import verifies the original prefix, the last run, the ledger tip and the intake settings. The next batch inherits the prefix's image and extraction charges. The importer rereads a replaced file, a changed prefix or a continuation of the last message. For an export directory, use `import gog-export --dir DIRECTORY`. The reader accepts the synthetic v0 manifest and the account layout with `labels.json`, `messages/index.jsonl` and EML files.

Use the same archive with these commands.

- `threads --changed-since 0` lists updated conversations. `thread --id ID` returns Knowledge rows. The Gmail and owner-only projections use `--format gmail` and `--format gmail-owner-export`.
- `mcp` serves read-only keyword search and thread retrieval over standard input. Supply the archive and config flags before the command. Each request selects its own account.
- `upgrade --check` rehearses a migration on a private copy. `upgrade` validates the archive and upgrades it when needed. `upgrade --list-backups` also works if the source file is missing. `recover --backup NAME --output-dir NEW` creates a separate copy after checksum and identity verification.
- `metadata`, `crawlbar status`, `crawlbar doctor` and `crawlbar search TEXT` inspect an archive. To test installation, build a binary named `mailcrawl` under the lab, provide a synthetic `crawlbar` at `$lab/bin/crawlbar` and set HOME to a private directory under the same lab.
- `fetch` reads through a synthetic Executor. `sync` uses the confirmed checkpoint and skips previously stored messages. Start with `--since` and `--until` in Unix seconds. Use `--executor-account fixture --executor-namespace tools.gmailmcp --executor "$lab/bin/executor"` and set HOME under the lab. Each read is limited to listing labels, searching threads or reading one thread or message. With the original message unavailable, the structured record retains its distinct provenance.
- `forget` previews removal of the agent-fetched messages. `forget --yes` removes those messages, prunes their ledger entries, updates the two search indexes and clears the sync cursor. Owner exports and shared images survive. Cleanup checks the content digest again after commit. An unreadable peer archive prevents file cleanup.
- `from-me` previews sender attribution. Only `from-me --apply` persists changes.
- Copy the repository's `mailcrawl/rules-v0.json` into the lab. Pass that path with `rules --rules FILE` and `dry-run --rules FILE`. Use `review queue` to see undecided conversations. Decisions and undo preserve their source and history.
- Enable `embeddings` and `search-embedding` in the TOML `[inference]` table. Use `embedder = "fake"` or `"scripted"` for deterministic synthetic tests. The default local provider is `gemma`. Run `embed`, `search --semantic TEXT`, `knn` or `bench --sample 5 --embedders fake,scripted`.
- Jev and review HTTP tests require an explicitly configured loopback fixture. The client refuses other destinations. No credentials or external provider calls are needed.

## Compatible command help

Use `mailcrawl --help` or append `--help` to a command, such as `mailcrawl import mbox --help`. The help covers the Python CLI contract. Native extensions include `embed --rebuild-vectors` and the experimental MBOX options `--previous` and `--export-attachments`. Pass full flag names. The lab rejects conflicting archive, config and Executor options.

## Compare with the reference

From this directory, set `binary` to the verified absolute path. Only for the two historical comparisons, set `MAILCRAWL_REFERENCE` to an external checkout of [the archived Python code](https://github.com/TheAngryPit/mailcrawl/tree/31e9131ce7b99802169c4fa4e1c0e2e0c00ce66a). Use its Python test environment, Node and Blood Anything 0.3.0 for the comparisons. The executable runs its inference worker in a child with a restricted environment.

```sh
python3 -B verify-parity.py "$binary"
python3 -B verify-isolation.py "$binary"
python3 -B verify-knowledge.py "$binary"
```

The first check records the Python CLI, checks for reference drift and replays 378 synthetic cases. The second rejects mixed accounts and collisions with protected outputs. The third uses the pinned Knowledge reader and checks pagination, thread rows, normalized snapshots, concurrent publication and incomplete writes.

`knowledge check` validates the archive. `knowledge list --after 0 --output FILE` enumerates changes. Use `knowledge threads --id ID --output-dir DIR` to write one Gmail-shaped JSON file per conversation. Add `--strict` for the owner export and a `batch.json` selection. Use `thread --id ID --format rows` for normalized rows on standard output. Use `knowledge prepare --id ID --output-dir DIR` for a local Knowledge batch. Preparation reads typed messages from the archive directly. Only the export commands build Gmail JSON. The destination must be new. From inside the lab, relative output, config and contract paths use the current directory. Outputs must stay outside the archive and inside the same lab. Preparation stops at local files. It leaves ingestion and scheduling to the owner.

Thread rows, MCP and Knowledge preparation use the archive's `is_from_me` verdict. A matching `From` header or an inconsistent `SENT` label cannot override it. This deliberately differs from the pinned reader on spoofed senders and verified aliases. Raw Gmail-shaped output still preserves its original headers and labels.

The reader displays the first mailbox in `From` and checks the first mailbox in `Reply-To` for automated senders. It keeps the order of `To` and `Cc` recipients in comma and semicolon lists, including groups. Comments and quoted names do not introduce new recipients. The reader skips an incomplete mailbox at the next separator. An unterminated quote or comment hides the rest of that header so an address inside it cannot become a participant.

If a directory sync fails after publication, the command exits with code 2. The JSON response includes `"published": true`, the `destination` path and `"durability": "unknown"`. Inspect the complete output at that path before retrying. A retry cannot overwrite it.

## Local text and image models

Supply a local directory for each provider used. The worker verifies the model, tokenizer and configuration files before use. It never downloads weights. Both providers use Apple MLX on native Apple silicon with the Metal bundle included by the build.

| Provider | Directory variable | Model | SHA-256 of model.safetensors |
| --- | --- | --- | --- |
| `gemma` | `MAILCRAWL_GEMMA_MODEL` | google/embeddinggemma-2, BF16 | `197a32965d4b1105faf060417baa899e193fb73cd401f42ec9295234d5553d79` |
| `mlx` | `MAILCRAWL_MLX_MODEL` | mlx-community/embeddinggemma-2-8bit, affine group size 64 | `6b7e97f9687ad422ab3625a1cdf6002892187d7dd04d01b2a09253fa1e5d4cfd` |

Use `bench --sample 4 --embedders gemma,mlx` to compare both on a private synthetic copy. The two providers produce 768-dimensional vectors. Rankings can vary with the provider and preprocessing. The archive records weight identity, preprocessing version, token limit and native batching policy. A mismatch requires `embed --rebuild-vectors` on the disposable copy. Rollback preserves the previous index if inference fails.

The native worker accepts 1 through 8192 text tokens. Larger inputs require more GPU memory. The MLX scheduler limit is not a hard allocation cap. The 8-bit binding checks native arm64 and rejects translated processes. To exercise the native quantization test outside the build script, set `MAILCRAWL_TEST_METALLIB` to the absolute path of `mlx-swift_Cmlx.bundle/Contents/Resources/default.metallib`.

The default `[inference]` setting `batch_size = 1` preserves the individual execution path. With a value of 2 or more, the indexer groups the classification and search text for one thread. It keeps different threads separate. `bench` groups the sample in draw order, then sends images individually. Text packets carry at most 32 rows and about 4 MiB. A model pass holds at most 8,192 padded tokens. The worker splits larger groups, excludes padding in attention and pooling and checks each returned vector.

Switching native indexing between individual and paired execution changes the index identity. Rebuild on a separate copy. Different tensor shapes can alter floating-point results enough to reorder close matches. On 5,000 synthetic conversations the two runs shared 8, 9 and 9 of the first ten results for three queries. The leading result changed for one query.

With verified local model directories, exercise variable lengths, Unicode, the sliding window, singleton and grouped frames and reordered inputs.

```sh
python3 -B verify-batches.py "$binary" gemma "$MAILCRAWL_GEMMA_MODEL"
python3 -B verify-batches.py "$binary" mlx8 "$MAILCRAWL_MLX_MODEL"
```

## Safety and verification

Each connection owns its prepared statements. An independent nonblocking lock covers import, commit and cleanup per archive. Concurrent imports into the same archive can report a busy error and need a retry. A crash may leave an unreferenced complete blob or an unpublished temporary file. No automatic deletion of abandoned files is attempted.

The tests exercise overlapping WAL connections, four writer threads, rollback on a deferred constraint, an SQLite page limit that forces automatic rollback, retry, attachment ownership, archive integrity and refusal of file replacement.

The CLI dispatches all command groups. The executable imports CrawlKit's control types for CrawlBar, its float32 vector encoder for SQLite and its HTTP transport for loopback fixtures. The wider CrawlKit conversion and full differential testing remain in progress. This package has no fallback to the mixed-language prototype. Keep installed applications, background jobs and production databases separate.

## Local MLX admission on macOS

Import, sync, CrawlBar status and ordinary search do not start an embedding worker. Even profiles with `search-embedding = true` use only keyword matches for ordinary search. To include vectors, enable that setting and request `search --semantic TEXT`. This intentionally replaces the old automatic keyword-first vector backfill. The `--embedder` flag alone never requests semantic search.

With `embeddings = true`, `embed` builds missing vectors on demand. A plain `knn` can use fresh native vectors without starting MLX. Request `knn --embedder mlx` explicitly to index pending targets as part of classification. A benchmark only runs the providers selected by `--embedders`.

The worker waits for its first request before opening a model. Native model sessions, including benchmarks, share a nonblocking advisory lock on the directory `/private/tmp/com.theangrypit.mailcrawl.mlx.lock`. Leave this empty directory in place. The kernel releases the lock on close or exit. Older binaries and unrelated processes do not participate.

The worker samples Darwin memory pressure and the combined physical footprint of the worker and its immediate caller at admission and during inference, including after layer evaluations. Only normal pressure with available readings and a total below 3 GiB allows work. The MLX scheduler limit is 2 GiB and the buffer cache target is 32 MiB. These cooperative limits cannot prevent a transient allocation between samples. No background monitor or mail log is created.

For embedding and search, `inference_busy` means the lease is unavailable. `inference_paused` indicates pressure, missing telemetry or an exhausted budget. The worker exits. The caller rolls back its open transaction. Previously committed vectors remain. Retry explicitly after pressure clears. There is no automatic retry loop or partial commit of a failed embedding transaction.

Use `bash verify-mlx-pressure.sh /absolute/path/to/mailcrawl /absolute/path/to/model8` with the native build library path, offline dependencies and a local MLX8 model. The disposable build simulates a warning after a Metal evaluation. The normal executable must recover on the same synthetic archive. The test does not change host pressure settings.

## Serving native EmbeddingGemma 2 on demand

The Apple Silicon build includes an optional foreground HTTP server. Use a disposable synthetic profile and the verified local MLX8 weights. The server requires no archive, account or Gmail access. Start it explicitly with the packaged binary and Metal resources. Supply a fresh random 32-byte secret as 64 lowercase hex characters via MAILCRAWL_ENGINE_TOKEN in the server and native API client environments. Use a trusted secret manager or generate it once for a disposable lab. Do not pass the value as a CLI argument, save it in the archive or export it to unrelated commands.

```sh
export MAILCRAWL_ENGINE_PORT=8090
export MAILCRAWL_ENGINE_MODEL=mailcrawl-eg2-mlx8-v1
MAILCRAWL_MLX_MODEL="$MODEL_DIR" mailcrawl serve-embeddings
```

Set the same token, port and model in the client process. Use the commands below with `max_tokens = 2048` and a fresh index. Stop the foreground server with Ctrl-C after requests finish. The CLI never starts this service automatically.

The listener binds only to 127.0.0.1. The server refuses startup without a valid token and checks Authorization Bearer before decoding the input or starting MLX. Stop the server and change the shared secret on both sides to rotate it. The token is independent of the index identity. This is local HTTP without TLS. Use only on a trusted host with synthetic text. Requests require the numeric loopback Host including the port, no Origin header and application/json. POST /v1/embeddings accepts one nonblank string or an ordered array of 1–32 nonblank strings, each up to 32768 UTF-8 bytes. The fixed model ID selects the pinned 8-bit weights. Indexing groups up to 16 eligible conversations per request, with classification then retrieval for each conversation. A pair always stays together. The client also splits at the 1 MiB encoded request limit. It checks the entire reply before writing rows, including the count, position and vector shape. Querying uses one string. Each request opens one MLX worker after validation and releases it before sending the response. HTTP 429 indicates a busy lease, 503 indicates unavailable inference or pressure. Retry explicitly.

Run `python3 -B verify-native-api.py /absolute/path/to/mailcrawl /absolute/path/to/model8` on an idle test host. It checks direct vector parity, ordered pairs, invalid requests, synthetic sync, MLX contention, indexing, search and service shutdown. It temporarily takes the native MLX lease for the contention check.

Run `python3 -B verify-api-volume.py /absolute/path/to/mailcrawl /absolute/path/to/model8` separately to exercise 1,081 generated texts across 37 authenticated requests on macOS. The harness samples the listener and direct child physical footprint about every 50 ms. It stops submitting work on pressure or a sampled 3 GiB budget breach. The native worker checks pressure and memory during inference. Sampling can miss brief peaks. This measures HTTP requests, not archive throughput. The CLI permits 1 MiB replies for native index batches. Single queries and other providers retain the 64 KiB limit. Native index batches allow 60 seconds for headers and 65 seconds total.

To measure the full indexing path, run `python3 -B verify-index-batches.py MODEL_DIR 17 BINARY [OTHER_BINARY ...]` under the machine’s resource coordinator. Each candidate gets a fresh synthetic MBOX, an authenticated listener and a private SQLite archive. The test includes the last partial batch, replays indexing and compares the stored classification and retrieval vectors. Time covers the first embed command. Sampled memory includes the CLI, listener and MLX worker.

## Connecting a local text embedding engine

Use a trusted local service and a disposable synthetic profile. Only an explicit `--embedder api` permits this provider. The CLI connects to `127.0.0.1` on a numeric port from 1025 through 65535. It does not start a server. Only the native mailcrawl-eg2-mlx8-v1 model receives the bearer token. Other model IDs retain their existing unauthenticated loopback protocol. Remote URLs are unsupported. The local service can see the text it receives. Keep it offline and disable request logging.

Set `embeddings = true` and `search-embedding = true` in the profile's `[inference]` section. Set both variables in the calling environment. Use a new model ID for any change of weights, preprocessing or embedding space.

```sh
export MAILCRAWL_ENGINE_PORT=8090
export MAILCRAWL_ENGINE_MODEL=example-text-v1
mailcrawl --home "$LAB/archive" --config "$LAB/config.toml" embed --account personal --embedder api
mailcrawl --home "$LAB/archive" --config "$LAB/config.toml" search Orchid --account personal --semantic --embedder api
```

The service accepts `POST /v1/embeddings` with a JSON object such as `{"model":"example-text-v1","input":"task: search result | query: Orchid"}`. Return HTTP 200 with the identical `model` and a `data` array containing exactly one object at `index` 0. Its `embedding` must be a nonzero array of 1 to 4096 finite numbers matching MAILCRAWL_ENGINE_DIMENSIONS (default 768, fixed at 768 for native EG2). MailCrawl normalizes the vector. The client permits 1 MiB per request, 256 KiB per response and 15 seconds per call.

For other model IDs, indexing sends two sequential text inputs per pending conversation, for classification and retrieval. A semantic query sends one query when an index is available. The adapter does not send attachment files or image bytes. Network, shape and identity errors do not fall back to MLX. Keep a separate index for each provider, port and model. Image-only mail gets text metadata embeddings only. This adapter does not translate an existing MLX index.

Run `python3 -B verify-engine-api.py /absolute/path/to/mailcrawl` for the local synthetic protocol test. Run `bash verify-demand.sh` with the native build library path to verify worker entry directly using a disposable instrumented executable.

Run `python3 -B verify-batch-rollback.py BINARY` for the offline failure case. The synthetic HTTP fixture deliberately reverses the last pair after a successful 32-text response. The next valid run must recompute all 17 conversations and a subsequent replay must submit no requests.

### Experimental text-only GPU worker

In the **lab build directory** from `build-native.sh`, keep `mailcrawl-embed` beside `mailcrawl` and the existing Metal bundle. The release tarball does not include this experimental worker. Use separate disposable archives for comparisons. Set `MAILCRAWL_MLX_OPTIMIZED=1` on both the foreground server and API client in the preceding example. Set `MAILCRAWL_MLX_JIT=1` on both to compile the full token-to-vector forward pass. Unset both for the original engine. Profiles use distinct index identities. The native server checks the requested profile before inference. Third-party clients targeting the optimized local server must send `X-MailCrawl-Profile: gpu-v1` or `gpu-jit-v1` as appropriate.

The Blood worker accepts only framed text batches on inherited pipes. The parent owns authentication and HTTP. Rows are stably grouped by exact token count, with at most 32 rows and 1,024 tokens per multi-row group. Longer inputs run alone within the original 2,048-token limit. The worker restores input order before returning vectors. One compiled shape is retained per live session. Tokenization, scheduling and serialization remain outside JIT. The model is released after approximately two idle seconds. The server retires the worker on an idle tick and can accept new work on the same listener. Pressure checks and the shared MLX lease still apply.

Run `python3 -B verify-ranked-api.py MODEL_DIR REFERENCE_BINARY CANDIDATE_BINARY` with the original binary as reference. Repeat with `MAILCRAWL_MLX_JIT=1`. This tests 33 synthetic conversations, six top-ten rankings, profile mismatch, worker retirement and the first query after reload. Footprints sample the indexing client, listener and its children every 50 ms. The reference and candidate use separate disposable stores. Numerical differences are possible even with identical rankings. Keep JIT opt-in for mixed lengths because compiling many different shapes can outweigh execution savings.

## On-demand joint media input (experimental, Apple Silicon)

With the independent EG2 worker built and the full pinned model available, pipe one MIME message into the decoder. Use an existing private, canonical, owner-only scratch directory. The output is binary and contains sensitive decoded media.

```sh
set -o pipefail
mailcrawl eg2-packet "$SCRATCH" < synthetic.eml |
  EG2_MODEL="$FULL_MODEL" eg2 --embeddinggemma-worker > result.bin
```

This command runs before account and database initialization. It never starts MLX itself. The existing search and sync paths remain independent. A successful packet has kind 4 and contains the subject/body and supported MIME attachments in order. The worker returns one framed 768-dimensional vector. See ../eg2/README.md for framing. The caller owns model lifetime and may feed successive complete packets to a single worker.

The decoder accepts up to 16 MiB of input and four attachments. It uses /opt/homebrew/bin/ffmpeg with a fixed demuxer, a minimal environment and an eight-second timeout per conversion. Canonical mono 16 kHz PCM16 WAV goes directly into the packet. Other files are staged exclusively with mode 0600 and unlinked on normal return and handled failures. Check scratch after forced termination. This is an experimental local decoder, without a separate OS sandbox for hostile files.

Supported MIME types include PNG, JPEG, WAV, MP3, MP4 audio and MP4 video. Images use a padded 384-pixel square. Audio includes at most the first 11.2 seconds. Video samples the first frame and then at intervals of at least 15 seconds, up to eight frames. It uses the visual stream only. Supply audio as a separate part. Unknown attachments, failed decoding or malformed output reject the packet. Long inputs can exceed the worker's token budget. No transcript, persistent index or background job is created.

### DeckMedia experiment

Use an explicit, sibling deckmedia executable built from ../deckmedia. The command below reads one message from stdin, decodes in memory and emits the usual EG2 type 4 packet. It requires no scratch directory. The existing PRIVATE_SCRATCH invocation still selects the FFmpeg baseline. Do not mix engine profiles in an existing index.

```sh
set -o pipefail
mailcrawl eg2-packet --deckmedia < synthetic.eml |
  EG2_MODEL="$FULL_MODEL" eg2 --embeddinggemma-worker > result.bin
```

The helper path is relative to the running executable and cannot be specified by a message. Failures abort the document. Ordinary search, sync and status never enable this path. See ../deckmedia/README.md for format and resource limits.

For a short, explicit group of messages, eg2-packet --deck-source emits a length-prefixed document for a caller managing deckmedia --burst. Read one reply before submitting another. See ../deckmedia/README.md. The single-message default is unchanged.

### On-demand local MLX-VLM experiment (Apple Silicon)

Place the sibling project files `mlx-vlm/{worker,encoder}.py` under
`<binary-directory>/mlx-vlm/`. Set absolute paths in `MAILCRAWL_VLM_PYTHON`
(tested Python 3.11 with mlx-vlm 0.8.1), `MAILCRAWL_VLM_MODEL` (local EG2
8-bit directory matching the hashes in worker.py) and optionally
`MAILCRAWL_VLM_PACKAGES` (trusted site-packages). No automatic downloads.
Use an existing private, empty, mode 0700 directory.

    mailcrawl embed-eml /absolute/private/scratch < synthetic.eml > reply.bin

Success returns a zero byte, big-endian length 6144 and 768 little-endian
float64 values. Check exit status before consuming output. This path exits
after one request, without opening an archive. It does not enable background
indexing or change sync or search. Stock /opt/homebrew/bin/ffmpeg handles
media except compatible PCM WAV. Limit input to 16 MiB and four attachments.
One audio clip up to 11.2 seconds, up to eight frames per MP4 sampled at
15-second intervals, no video soundtrack. Images are padded to 384 square.

For short batches, start the same Python with `-I -B /absolute/path/to/worker.py
--embeddinggemma-worker` and the same settings in a private environment.
Send one binary `mailcrawl eg2-packet /absolute/private/scratch` output at
a time and read one complete reply before sending another. Close stdin when
done. The session exits after 2 idle seconds, 32 requests or 150 seconds.
Single request supervisor timeout is 60 seconds. Both modes share the native
MLX lock. MLX memory setting 2 GiB, cache 32 MiB. The supervisor checks
macOS pressure and caller + supervisor + encoder footprints every 25 ms.
It stops inference at 3 GiB, on missing readings or elevated pressure.
Sampling cannot prevent momentary overshoot. FFmpeg runs separately before
one-shot inference. No retry or fallback on refusal.

Run `python3 -B ../mlx-vlm/test_worker.py -v` for model-free tests.
The eg2-lab scripts vlm_live.py and vlm_peak.py require a synthetic lab
directory with bin/mc, bin/mlx-vlm, scratch, cases.json, named EML files
and output from a successful one-shot joint.eml invocation.

### Explicit MLX-VLM archive indexing

Use the offline setup above. Set MAILCRAWL_VLM_SCRATCH to an absolute,
canonical, private directory (0700). In a synthetic profile enable
`embeddings=true` and `search-embedding=true` under `[inference]`.
Pass the profile's existing --home and --config arguments before the command.

    mailcrawl embed --account personal --embedder mlx-vlm
    mailcrawl search "Orchid" --account personal --semantic --embedder mlx-vlm

The flag is required on each inference command. Regular searches bypass
the model. Only pending conversations start an indexing session. Each
session handles up to 16 classification/search pairs sequentially, or
32 stored image vectors. Images use stock FFmpeg and a separate session.
The segments-v4 index keeps independent vectors for local audio and
video alongside the existing thread index. Semantic search uses the
best cosine match for each fresh thread. This includes the text/image
score and individual segments. The segment comparison scans the live
segment vectors. Cost grows with the number of stored segments.

Import synthetic MBOX with `--export-attachments` to retain local media.
For new content, the indexer checks private paths, sizes and SHA-256
digests, then stages one verified file at a time. It streams mono PCM16
at 16 kHz in ten-second windows. MP4 video also yields groups of four
frames on a five-second sampling grid. The first audio stream is
indexed separately when present. Incomplete final groups are retained.
A short event between sampled frames can be missed.

When a media segment wins, the result identifies the message containing
that attachment. In JSON, the optional media object includes attachment_id,
kind (audio or video), start_ms and end_ms. The half-open range locates
the matching window on the file timeline, not an exact word or frame.
The final window is clipped to the stream duration when available. An
unknown start is treated as zero. Non-JSON explicit MLX-VLM semantic
search prints the archive key, subject, attachment and time range.
The previous segments-v3 index needs an explicit vector rebuild.

The single-message embed-eml command retains its previous limits.

Set MAILCRAWL_VLM_FFMPEG to an absolute path to a trusted ffmpeg binary.
Its sibling ffprobe checks MP4 audio streams. The two programs are called
directly, with no shell, DeckMedia process or network protocol. The default
remains /opt/homebrew/bin/ffmpeg. No automatic fallback on failure.
Deckard FFmpeg 8b88fcd7314493fc0a66cb1d84dc48ecd215a58c was tested with
WAV and H.264 MP4 with and without ALAC. Image handling is unchanged.

The current bounds are 64 distinct supported media files per thread,
32 MiB per file, 1,440 windows per track and 600 seconds per decoder
process. A failed decode or inference rolls back the transaction.
At most 16 MiB of distinct media packets are staged for a model batch.
Identical packets in that batch share inference. A changed thread reuses
previously indexed digests within the thread. A changed file is decoded
again in full. Rebuild explicitly to change model or preprocessing.

A different vector identity requires an explicit rebuild. A refusal rolls
back the transaction. Check the reported reason before trying again.
The helper waits up to 250 ms for valid startup measurements before
allowing model loading. Pressure or missing measurements can still stop
inference. Diagnostic messages contain no message text or attachment data.

Run verify-vlm-index.py with the test binary and synthetic joint.eml from
eg2-lab as arguments. It creates its own temporary archive.

Run `python3 -B verify-vlm-media.py ABSOLUTE_BINARY ABSOLUTE_DATA_DIR`
with synthetic voice1.wav, voice2.wav, music1.wav, music2.wav, video1.mp4, video2.mp4 and image.png supplied separately. Set
`MAILCRAWL_VLM_CHECK_INTEGRITY=1` for missing and corrupt file checks,
rollback and incremental mixed-media indexing. Each invocation uses a
new disposable archive. The benchmark identifies the expected thread
by the imported attachment's digest and disables lexical scoring.


Use verify-vlm-segments.py with the same arguments for late speech, video
soundtrack and late visual retrieval. verify-vlm-incremental.py uses a
333-second synthetic WAV and a reply in the same thread. Both scripts
create disposable archives and require the local offline model setup.

For AAC in M4A and MP4, run verify-vlm-segments.py with
MAILCRAWL_TEST_AAC=1 and MAILCRAWL_TEST_HUMAN=1. The fixtures use the
Apple AudioToolbox encoder. The decoder is selected by MAILCRAWL_VLM_FFMPEG.
Run verify-vlm-scale.py with the same binary and synthetic data paths
for the one- and two-million-segment CLI benchmark. Allow 32 GiB of
free temporary storage. The benchmark generates background vectors in
SQLite and times retrieval, not inference over millions of media clips.

To compare with a baseline, supply its absolute executable path as a third
argument to verify-vlm-scale.py. Each executable must have its own matching
mlx-vlm directory. The benchmark alternates the order of four paired runs
per size, hashes the full JSON response and checks three more queries.
Both processes search the same generated archive. Keep the baseline and
candidate on the same model, Python environment and SQLite build.

Explicit MLX-VLM searches use the same exact cosine scan. When SQLite
mapping is available and disabled by default, the search connection can
map the first 1,536 MiB of the main file after the embedding worker exits.
Later pages use ordinary reads. File-backed resident pages can raise RSS
even if the measured physical footprint barely changes. This setting does
not persist in the archive. Loading trusted Python dependencies overlaps
the verification of local weights. The model and tokenizer wait for all
file hashes to match.

### Shared embedding contract

CrawlKit Blood owns the local space identity, dimension bounds and normalization.
MailCrawl imports `crawlkit.embedding` from the [CrawlKit Blood Edition](https://github.com/TheAngryPit/crawlkit-blood-edition).
Keep the CLI and optional setup recipe together when using
providers with dimensions other than 768.

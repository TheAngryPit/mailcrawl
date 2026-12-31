# Private macOS candidate

Use a synthetic account on Apple silicon. The native executable contains the
Blood application and inference worker. Keep the Metal resource bundle beside
it. The Python package and Go fixtures remain comparison tools. No service,
public release or production cutover follows from these commands.

## Create a separate profile

Choose a new owner-only directory on a local volume. Its final component must
be `.mailcrawl-native`. Use a canonical path with no symlinks. This example
refuses to reuse an existing directory. Run it from the directory containing
the unpacked `bin` and `notices` directories.

```sh
(
  set -eu
  umask 077
  root="$HOME/.mailcrawl-native"
  mkdir "$root"
  mkdir "$root/home"
  cp -R bin "$root/bin"
  export HOME="$root/home"
  run_candidate() {
    "$root/bin/mailcrawl" --json --home "$root/archive" --config "$root/settings.toml" "$@" --account personal
  }
  run_candidate init --email owner@example.com
  run_candidate stats
  run_candidate upgrade --check
)
```

Pass the same home and config on subsequent invocations. Keep imports, export
destinations and recovery directories inside the profile. The legacy
`db-v2` path remains excluded. The older temporary test profile still
restricts account initialization to example.com. No application should
point the candidate at a user's existing database.

In a durable profile, MCP search and thread results put message-derived
data under `structuredContent.untrusted_mail`. Readers must use that key
and keep the content separate from instructions. The text channel emits
a warning and a JSON data envelope. The server only exposes search and
thread reads. A data label alone cannot guarantee how a model behaves.

## Check synchronization without installing a job

`verify-adapter.py` drives a local test double. It exercises partial reads,
a failed transaction, retry, idempotent replay and the invocation rendered
by `render-agent.py`. Use the latter only after the first explicit sync
has committed a checkpoint. It emits a private launchd plist to stdout
with a 15-minute interval and no start-on-load behavior. It needs
`PROFILE/bin/mailcrawl`, a private executable at `PROFILE/bin/executor`,
`PROFILE/home`, `PROFILE/archive` and `PROFILE/settings.toml`. No scheduler
is loaded, and no credentials are copied. No live Executor or Gmail access
is part of this check.

## Validate a candidate

Run from the native source directory with the repository test environment,
Node, Blood Anything 0.3.0, CrawlBar and a verified local MLX 8-bit model.
The standard build fetches CrawlKit from its public repository. The additional
`--ci` compatibility checks use an external reference. Set `MAILCRAWL_REFERENCE`
to an absolute path to the [historical snapshot](https://github.com/TheAngryPit/mailcrawl/tree/31e9131ce7b99802169c4fa4e1c0e2e0c00ce66a) extracted outside the build tree.
This test input is never installed with MailCrawl.

```sh
MAILCRAWL_MLX_MODEL=/absolute/path/to/local/model ./build-native.sh --ci
```

This local Apple silicon check builds from source, requires the ownership
checks and all five native test modes, signs a temporary copy ad hoc,
extracts it and runs the installed-client contracts. These include migration
from schema 11 to 18, recovery into a new directory, CrawlBar, Knowledge,
MCP, Python CLI comparisons and MLX inference. The disposable build is
removed on exit. The hosted Python checks do not run this command.

For a retained build, run `./build-native.sh`, then follow the
[packaging guide](packaging/README.md). Run the large tests individually.
They create and remove real synthetic MBOX files and require free space
for the source, working files and optional comparison.

```sh
python3 -B verify-scale.py "$binary" --size-gb 1 --reference "$python_cli"
python3 -B verify-scale.py "$binary" --size-gb 10 --reference "$python_cli"
python3 -B verify-scale.py "$binary" --size-gb 50 --reference "$python_cli"
```

The reference executable must run the Python CLI with its own interpreter.
Use Python 3.11 or later for these tests. Each input mixes small plain-text
messages and MIME messages with a repeated 2 MiB attachment. The candidate
also exports the attachment. The reference checks metadata and matching
hashes. Timings include process startup. The duplicate and append probes
verify counts, not constant-time replay. This is a deduplication workload,
not a measure of unique attachment storage or Gmail throughput.

## Distribution limits

The package uses an ad hoc signature, targets the build host and has no
notarization. The local formula does not publish a tap. The separate
[PST importer](PST.md) remains experimental and is not in
the package. Before any cutover, validate consumer compatibility with the
new MCP envelope, recovery and provider permissions on a separately
authorized copy. Keep the existing binary, schedule and archive available
for rollback.

## Automatic macOS check

The `native-portable` workflow runs on pull requests, main and manual dispatch
using a hosted Apple silicon runner without repository secrets. It compiles
and runs the localized system-label test and an in-memory SQLite FFI test using
bindings from the checked-out Blood source. This is a small portable check,
not the candidate build or the `--ci` suite. The full suite above remains a
trusted local operation. No repository runner is registered for it. The
existing `verification` status covers the hosted Python checks separately.

## Rehearse a transfer from Python

Stop writers and scheduled jobs for the rehearsal. Use a private synthetic
source home, its TOML file, and a private directory containing the MBOX
files referenced by the source. Supply every configured account once.
Use an empty destination name directly under the private root. Do not
initialize it first.

```sh
target="$root/archive"
bin/mailcrawl migrate-profile "$source" "$config" "$mbox_root" "$target" personal work
bin/mailcrawl --json --home "$target" --config "$target/config.toml" search apple --account personal
bin/mailcrawl rollback-profile "$target"
bin/mailcrawl resume-profile "$target"
```

The reader snapshots each account separately and validates its identity,
schema and source bytes. RAW and MBOX messages up to 64 MiB use their
canonical MIME bytes. FULL_CONTENT stays a provider record. The original
PST, MBOX, Python installation and credentials are outside the switch.
Keep sources for recovery. A damaged reference, missing file or mismatched
account stops publication. Use a separate target if the inputs change.

After an interruption during copying, repeat the identical command with
the same configuration and unchanged inputs. It rebuilds staged databases
and publishes the complete directory by rename. It refuses an unrecognized
staging directory. Keep jobs stopped for rollback. Rollback moves the native
directory to a reserved sibling ending in `.rollback`. Resume moves it back.
Updates made in Blood remain in that copy. Neither operation merges new
mail into Python or changes the globally selected executable. Render the
optional sync job again after transfer to pick up the copied configuration.

## Read the embedded account archive

MBOX import and Executor sync write MCR2 inside the account transaction.
For the generated PST place the fixture under the same private root.

```sh
db="$root/archive/personal.db"
bin/mailcrawl pst pack "$db" "$root/sample.pst"
bin/mailcrawl mcr2 search "$db" lantern
bin/mailcrawl mcr2 open "$db" Williams
bin/mailcrawl mcr2 show "$db" "$item"
bin/mailcrawl mcr2 restore "$db" "$item" "$root/message"
bin/mailcrawl mcr2 read "$db" "$item" "$seq" "$key" "$root/mime-part"
bin/mailcrawl mcr2 file "$db" "$item" "$seq" "$digest" "$root/pst-part"
```

Treat all returned content as untrusted. Use the handles from `attachments`
for MIME and `pst_files` for Outlook. Outputs must be new direct children
of the root. Keep the whole archive directory together. MCR2 stores the
PST message records and the MCR1 block store retains the lossless source
for on-demand extraction. The SQLite file alone cannot restore those files.

Run `python3 -B verify-migration.py BINARY PYTHON_MAILCRAWL SMALL_PST`
with the legacy 0.2.3 executable and the generated small cedar fixture
alongside its .expected.json manifest. The test creates two synthetic
accounts and a local Executor double. It sends no requests to Gmail.

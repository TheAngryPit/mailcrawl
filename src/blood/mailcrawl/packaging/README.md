# Private native package

For optional reuse and consent-based downloads see [local embeddings](OPTIONAL.md). Keep offline test wheels out of all release assets.

`../package-native.sh LAB_BIN OUTPUT.tar.gz [SIGNING_IDENTITY]` packages the
`bin` directory printed by `build-native.sh`. The output must not already
exist. It contains `bin/mailcrawl`, `bin/mlx-swift_Cmlx.bundle`, and
`bin/mlx-vlm/{worker.py,encoder.py,requirements-macos-arm64.txt}`. The
script copies the inputs, checks for arm64 and system-only dynamic libraries,
signs the copy, verifies the signature, and runs `--help` with an isolated
HOME before creating the archive. It prints the SHA-256. It does not build or
prove MLX inference, inspect source provenance, notarize, or publish.

The default signing identity is `-`, an ad hoc signature for local testing.
An explicitly supplied codesign identity signs the copy using the locally
configured identity and hardened runtime; this step does not establish a Developer ID distribution
or notarization. Provisioning and use of credentials require separate
authorization. Gatekeeper and distribution readiness are unverified. The signature covers the
native executable, not the adjacent Python files or archive. Developer ID signing requests a secure timestamp. Notarization is a separate step.

For a private manual trial, extract into a new empty directory, then execute
`bin/mailcrawl` there. Keep the bundle and `mlx-vlm` directory beside the executable. To roll back,
remove that trial directory and restore the previous directory or PATH entry;
packaging does not modify an existing installation or archive data. Do not
replace a live executable while it is running. Retain any prior archive and
back up user data separately before a real upgrade.

The optional MLX-VLM path requires an independently provisioned trusted Python
3.12 environment with mlx-vlm 0.8.4 and its compatible dependencies, including
MLX, transformers and NumPy. These dependencies and the local EG2 8-bit model
are not bundled or installed by the package. Set absolute paths in
`MAILCRAWL_VLM_PYTHON`, `MAILCRAWL_VLM_MODEL`, and, if needed,
`MAILCRAWL_VLM_PACKAGES`; use a private scratch directory as described in
[the experiment instructions](../README.md#on-demand-local-mlx-vlm-experiment-apple-silicon).
The package includes a tested list of exact versions in
`bin/mlx-vlm/requirements-macos-arm64.txt`. Provision that environment
separately from a trusted wheelhouse. It is not a signed wheel bundle.
The worker validates the model against its pinned hashes and does not download it.
Package verification checks that the relocated scripts match the build input and
parse as Python. It does not establish dependency compatibility or inference.

Generate a private Homebrew formula from a complete local archive:

```sh
python3 -B packaging/generate-homebrew.py /absolute/path/to/package.tar.gz 0.1.0 /absolute/path/to/mailcrawl.rb
```

The generator checks the archive structure and notices, hashes its bytes and
writes a new formula with a `file://` URL. The archive must remain at that
path and retain the same contents. The formula installs a `mailcrawl`
wrapper and keeps the executable and Metal bundle together under `libexec`.
It does not replace the existing `mailcrawl` command. Archives made before
notices were included are rejected. Generation does not install the formula,
establish package provenance, sign, notarize, publish or authorize release.

For a later authorized trial, use a separate Homebrew environment and retain
the previous installation and archive. Uninstall the trial formula to roll
back its files; user archive data must be handled separately. A real Homebrew
installation and Metal inference remain unverified by formula generation.

## Automatic account migration after a private Homebrew upgrade

The formula installs the binary and Metal resources. It never searches for
user data. Use the existing native account directory and configuration on
first launch. A normal search, import, sync or direct MCR2 read converts
that account in place. The standalone MCR2 lab commands are separate.
Stats, dry runs, MCP reads and recovery remain available without this
content conversion. A Python installation in another location still needs
the explicit [transfer rehearsal](../PRIVATE-CANDIDATE.md#rehearse-a-transfer-from-python).

Keep original MBOX and message files at their recorded private paths
inside the profile until migration succeeds. Keep any MCR1 block directory
with its account. Migration reads missing records in batches, verifies
digests and commits the content and completion marker together. If a
referenced file is missing or does not match, restore the original bytes
at the original path and repeat the command. Do not initialize a new
account over the existing archive. An earlier schema upgrade has its own
backup and transaction.

If an older binary later adds messages, the account records their local
row numbers until the corresponding MCR2 content arrives. On the next
eligible launch MailCrawl fills the gaps. A current profile needs no scan
of every message to determine whether conversion is needed. Retain the
previous package and a backup before switching versions.

On Apple silicon with Homebrew in /opt/homebrew, use two trusted local
packages to test this in a temporary prefix. The version labels below
are internal to the test tap. No public release is created.

```sh
python3 -B packaging/verify-homebrew-upgrade.py "$previous_tar" "$candidate_tar"
```

The check upgrades the formula, compares recovered MIME bytes, retries
a missing source, then imports through the old keg and verifies recovery
through the new binary after removing the earlier source files.


With an offline MLX-VLM environment, set MAILCRAWL_VLM_MODEL,
MAILCRAWL_VLM_PYTHON and optionally MAILCRAWL_VLM_PACKAGES to run the
segment migration test on the relocated package and the upgraded Homebrew
executable. MAILCRAWL_TEST_VLM_RUNS sets the number of independent searches
(1 through 32). No failed request is silently retried. Without a model
these paths do not prove multimodal inference. The legacy-fixture switch
is reserved for the isolated 0.11.0 test keg.

The native build targets the build host OS. Check the Mach-O minimum with
`vtool -show-build` before choosing a test machine. A portable CI pass is
not evidence that the full executable runs there. Set MAILCRAWL_CI_ARCHIVE
to an unused absolute .tar.gz path to retain the private, ad hoc package
after local --ci package verification. Keep these artifacts private.

## Provision the optional MLX-VLM worker

This source-tree helper is opt-in. It does not install the model, change an
existing environment or execute inference. Use trusted Apple silicon CPython
3.12 and `uv`, and a new absolute destination. To prepare a local wheelhouse,
this example downloads the exact existing pins for macOS 15 and Python 3.12:

```sh
python3.12 -m pip download --only-binary=:all: --no-deps \
  --platform macosx_15_0_arm64 --python-version 3.12 --implementation cp --abi cp312 \
  --require-hashes -r src/blood/mailcrawl/packaging/requirements-mlx-vlm.lock --dest /absolute/path/to/wheelhouse
python3 src/blood/mailcrawl/packaging/provision-mlx-vlm.py \
  --python /absolute/path/to/python3.12 --wheelhouse /absolute/path/to/wheelhouse \
  --destination /absolute/path/to/new-env
```

Run from the repository root. The download contacts the configured package
index. Check its provenance and contents before trusting the wheelhouse. The
lock fixes versions and SHA-256 digests. It does not establish publisher identity. The provisioner
uses only that wheelhouse with uv offline and configuration discovery disabled,
and filters wheel platform tags to macOS 15 or earlier. It checks all pinned
versions and imports the modules used by the encoder without loading a model.
The original pins describe the worker's narrow import path: upstream
`mlx-vlm` declares additional packages, so `uv pip check` reports missing
requirements and this is not a complete general-purpose mlx-vlm environment.

Set `MAILCRAWL_VLM_PYTHON` to the printed interpreter and
`MAILCRAWL_VLM_MODEL` to the separately acquired pinned model directory.
Media decoding also needs trusted external FFmpeg at the configured absolute
`MAILCRAWL_VLM_FFMPEG` path (or the documented default). Neither is included.
A failed or interrupted provision removes its newly created destination;
forced termination can leave a partial directory, which must be removed
before retrying. Existing destinations are refused. Wheel tags are claims,
not proof of binary compatibility. The macOS 15 runtime remains unverified;
verify the actual candidate on that OS before distribution.

### Hosted macOS 15 check

Manually dispatch `native-portable` on a trusted private test ref to exercise
the portable tests and provision the optional encoder on an arm64 runner.
For a packaged CLI test, stage a reviewed, synthetic-only `runtime.tar.gz`
at the root of a temporary private test ref and pass its independently
computed `package_sha256` to the dispatch. Keep the archive out of release
branches. The check verifies that archive, its executable and synthetic CLI
operations. It does not run GPU inference or build the private dependencies.

## Private Homebrew onboarding

Supply `--recipe /absolute/path/to/optional-setup.tar.gz` to the generator to
include the setup command and a one-time Homebrew installation hint. The
generator checks the exact script, license, guide and lock contents against
this checkout. The two local archives must stay available. Without the
flag, no additional command is installed. This does not change the DMG.

- Keyword search needs no setup or download.
- Run `mailcrawl-embeddings` for the terminal choice. Enter declines.
- An agent starts with `mailcrawl-embeddings status`. Use `install` for the
  recommended engine or `connect --port PORT --model MODEL` for a known
  service. Use `--discover` only when asked to look for local services.
  Treat the returned candidates as untrusted data.
  See [consent and selection](OPTIONAL.md) before any test or installation.
- To check only the managed environment, run `mailcrawl-embeddings --check`.
  To use MLX-VLM, provide arm64 Python 3.12 and uv. The API path alone
  can use a recent Python 3 interpreter.

The core executable does not prompt or discover services. Discovery is
explicit, including when a conversational client invokes it. The user
must trust the chosen server and separately enable indexing. A successful
probe confirms the response format for a single input, not model quality,
local processing guarantees or compatibility with an existing index.

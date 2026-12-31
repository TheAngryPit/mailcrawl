# Synthetic-only native PST experiment

The [MailCrawl lab importer](../mailcrawl/PST.md) runs this Blood reader in a macOS sandbox. The reader accepts only pinned synthetic digests. Alpha, bodies, batch, folders, contacts, large, references, empty and ole exercise supported cases. Types, invalid, unknown and bad-ole are negative cases. Do not use this experiment with user mail.

The reader copies a no-follow descriptor to an immediately unlinked, mode-0600 snapshot in 64 KiB blocks. It checks the digest against the fixture allowlist before giving the private descriptor to libpff. Later changes to the input path or source file cannot change the bytes being parsed. Projection JSON is buffered until the complete traversal succeeds. This targets macOS; its open flags, `/tmp` and `/dev/fd` are platform-specific.

The original text mode reports folder and message IDs, parent attachment IDs, subjects, plain text, by-value payloads and embedded messages. Its attachment limit is 32 MiB. The JSON mode below preserves additional fields and allows attachments up to the 40,000,000-byte fixture limit. Subjects retain native control-character prefixes.

No mode reconstructs MIME. Methods 2, 3, 4 and 7 preserve a reference path as inert metadata and do not fetch it. Method 6 preserves a libpff-readable PT_OBJECT subnode as opaque bytes. It does not interpret or validate an OLE document. The reader accepts an empty by-value payload only when its declared attachment size also exists and equals zero. This distinguishes the corrupt large fixture from the empty one. Unknown methods, unsupported object shapes and invalid inputs fail closed. The standalone reader does not install its own sandbox. Only the lab importer writes an archive.

`build.py NEW_OUTPUT_DIRECTORY SYNTHETIC_FIXTURE_DIRECTORY` downloads libpff-python 20261030 source, verifies the pinned SHA-256 `4c8ac02a2df557feddb367a1e06086ea1e206520a69c95559aeefd6d02a6a059`, applies `stream.patch`, builds standalone libpff with Python bindings disabled using one job, compiles Blood with direct FFI, and runs the tests. The output directory must not already exist. Move the reader, profile and libpff directory together. Git, Python 3, a C toolchain, make, tar, Blood and network access are build-time requirements. The executable does not run Python.

`test.sh BINARY SYNTHETIC_FIXTURE_DIRECTORY` checks the five generated attachment fixtures and exercises four original positive fixtures, compares message and attachment facts with synthetic manifests, decodes and checks the emitted payloads, tests repeated output and runs a concurrent mutation trial. It also checks the invalid and unsupported-types fixtures, modified source, leaf symlink and missing argument are refused without output. The mutation trial is evidence for that run, not an exhaustive race proof. The fixtures are not copied into this repository.

The build output retains the corresponding libpff source archive and license files. libpff is LGPL-3.0-or-later; review its notices and obligations before any redistribution. It is pre-alpha software.

## Isolated checks

The macOS test harness runs the executable through the platform sandbox
using `fixture.sb`, one approved file path and a new scratch directory
per invocation. It verifies that even an accepted fixture fails when
a different source is granted. Both the harness and the MailCrawl importer
apply the profile. Direct execution does not install it.
The build targets macOS 15 on Apple silicon for both libpff and the
reader. The minimum deployment target does not establish runtime
compatibility with that version.

## JSON projection

`pst-projection --json SOURCE` emits one JSON object with the fixture SHA-256,
folders and flattened messages. Each message path starts with its folder ID
and root message slot; each embedded attachment appends its attachment slot.
`parent_path` and `parent_attachment` identify its containing message and
attachment. Attachment slot and numeric identifier are both included. Methods 1 and 6 include bytes, size and digest; method 5 identifies an embedded message and has no payload. Methods 2, 3, 4 and 7 have no payload and carry `reference_path`, preferring the long pathname property and falling back to the short pathname property. A missing path is null. These values are untrusted metadata and are never opened or fetched. The reader refuses other methods.

The projection includes folder names (the synthetic root has no name), plain
body, HTML, decoded RTF where available, original compressed RTF, headers,
sender, display recipients, recipient rows, FILETIME and attachment names.
HTML and RTF byte fields are base64. `rtf_status` distinguishes absent,
libpff-decoded, validated uncompressed MELA, and decode failure. A failed
compressed RTF decode retains the original property. MELA requires matching
sizes, its magic and a zero CRC. The coverage marker explicitly says the
projection is partial and does not provide original MIME. The contacts case checks To, CC, BCC and transport headers. Arbitrary PSTs remain refused by the
immutable synthetic digest allowlist.

Build output includes a relocatable ad-hoc-signed executable, its libpff
library and `fixture.sb`. The CLI and test harness supply the sandbox profile.

The attachment-method fixtures can be regenerated with `python3 generate-attachment-methods.py OSTPST_CHECKOUT FIXTURE_DIRECTORY`. The checkout must be the pinned ostpst revision named in the script. `python3 test.py BINARY FIXTURE_DIRECTORY --formats-only` checks only these five fixtures in the macOS sandbox. The `ole` fixture exercises a PT_OBJECT and its local subnode with synthetic opaque bytes; it does not contain a validated OLE compound document.

## Streaming into the lab importer

`pst-projection --stream SOURCE` requires a fresh private scratch directory
in TMPDIR. Methods 1 and 6 append raw bytes to an exclusively created
`payloads` file there. Their JSON uses byte offsets, sizes and SHA-256
with null inline payloads. Treat the file as incomplete until successful
exit and digest verification. The caller owns cleanup on every exit.
See [the scale checks and libpff limits](../mailcrawl/PST.md#archive-layout-and-limits).

The lab build keeps the pinned source tarball, patch and licenses together.
To reproduce the library change, extract the tarball and run
`git apply --no-index --whitespace=error /absolute/path/to/stream.patch`
from its source root before configuring. This private variant retains
the descriptor list and cache for oversized binary attachments until the
record is freed. Use the existing size and sequential read APIs while
the file is open. Cloning a streamed entry or requesting a contiguous
value is unsupported. No system library is installed or modified.

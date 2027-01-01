#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
umask 077
cd "$(dirname "$0")"
project="$PWD"
mode="${1:-build}"
[[ "$#" -le 1 && ( "$mode" == build || "$mode" == --ci ) ]] || { echo "Usage: $0 [--ci]" >&2; exit 2; }
if [[ "$mode" == --ci ]]; then
    model="${MAILCRAWL_MLX_MODEL:?Set MAILCRAWL_MLX_MODEL to a verified local MLX model directory}"
    [[ "$model" == /* && -d "$model" ]] || exit 2
    command -v crawlbar >/dev/null
    command -v blood-anything >/dev/null
fi

[[ "$(uname -sm)" == "Darwin arm64" ]] || { echo "Requires macOS on Apple silicon" >&2; exit 1; }
[[ "$(blood --version)" == "blood 0.0.26 "* ]] || { echo "Use Blood 0.0.26" >&2; exit 1; }
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
xcrun --find metal >/dev/null
xcrun --find metallib >/dev/null
export MACOSX_DEPLOYMENT_TARGET=15.0
unset LIBRARY_PATH
lab="$(mktemp -d /private/tmp/mailcrawl-p10.XXXXXXXX)"
if [[ "$mode" == --ci ]]; then
    trap 'cd "$project"; rm -rf -- "$lab"' EXIT
fi
printf 'Lab %s\n' "$lab"
mkdir "$lab/bin" "$lab/link" "$lab/db" "$lab/source" "$lab/source/mlx-swift" "$lab/tmp"
mkdir -p "$lab/project/inference-native" "$lab/project/inference-cli" "$lab/project/embedding-helper"
cp ./*.blood package.lock verify-ownership.sh "$lab/project/"
cp ./inference-native/*.blood "$lab/project/inference-native/"
cp ./inference-cli/*.blood "$lab/project/inference-cli/"
cp ./embedding-helper/*.blood "$lab/project/embedding-helper/"
mkdir "$lab/bin/mlx-vlm"
for helper in worker.py encoder.py requirements-macos-arm64.txt; do
    test -s "$project/../mlx-vlm/$helper" && test ! -L "$project/../mlx-vlm/$helper" || exit 1
    cp "$project/../mlx-vlm/$helper" "$lab/bin/mlx-vlm/"
done
auth="$project/gmail-auth"
xcrun swiftc -O "$auth/GoogleAuth.swift" "$auth/GmailTransport.swift" "$auth/Microsoft.swift" "$auth/IMAP.swift" "$auth/main.swift" -o "$lab/bin/mailcrawl-gmail"
for suite in AuthTests TransportTests MicrosoftTests IMAPTests; do
    xcrun swiftc -O "$auth/GoogleAuth.swift" "$auth/GmailTransport.swift" "$auth/Microsoft.swift" "$auth/IMAP.swift" "$auth/$suite.swift" -o "$lab/$suite"
    "$lab/$suite"
done
cd "$lab/project"
export TMPDIR="$lab/tmp"
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1
unset HF_TOKEN JEV_API_KEY TYPESAFE_API_KEY OPENAI_API_KEY ANTHROPIC_API_KEY MAILCRAWL_HOME MAILCRAWL_MLX_MODEL
export GIT_TERMINAL_PROMPT=0
blood pkg fetch
cmp "$project/package.lock" package.lock
blood --frozen pkg fetch --offline
blood --db "$lab/db" --frozen check
./verify-ownership.sh
blood --db "$lab/db" --frozen lint

upstream=4838dd67987ffb10bfa75005cdf5f8766171d3e8
source="${MLX_SOURCE:-}"
if [[ -n "$source" && "$source" != /* ]]; then source="$project/$source"; fi
if [[ -z "$source" ]]; then
    source="$lab/upstream"
    git clone --quiet --branch 0.33.1 --depth 1 --recurse-submodules --shallow-submodules https://github.com/ml-explore/mlx-swift.git "$source"
fi
extract() {
    local dir="$1" rev="$2" dest="$3"
    test "$(git -C "$dir" rev-parse HEAD)" = "$rev"
    mkdir -p "$dest"
    git -C "$dir" archive -o "$lab/component.tar" "$rev"
    tar -xf "$lab/component.tar" -C "$dest"
    rm "$lab/component.tar"
}
extract "$source" "$upstream" "$lab/source/mlx-swift"
for component in mlx mlx-c; do
    path="Source/Cmlx/$component"
    rev="$(git -C "$source" rev-parse "$upstream:$path")"
    extract "$source/$path" "$rev" "$lab/source/mlx-swift/$path"
done
swift build --package-path "$lab/source/mlx-swift" --scratch-path "$lab/swift-build" \
    --cache-path "$lab/cache" --build-system swiftbuild --configuration release \
    -Xcxx "-ffile-prefix-map=$lab/source=." --target Cmlx --jobs "${JOBS:-4}" >"$lab/mlx.log" 2>&1 || { tail -30 "$lab/mlx.log" >&2; exit 1; }
external="$lab/swift-build/release"
test -f "$external/mlx-swift_Cmlx.bundle/Contents/Resources/default.metallib"
/usr/bin/libtool -static -o "$lab/link/libmlx.a" "$external/Cmlx.o"
cp -R "$external/mlx-swift_Cmlx.bundle" "$lab/bin/"

sqlite="$lab/source/sqlite"
mkdir -p "$sqlite/include" "$sqlite/lib"
archive="${MAILCRAWL_SQLITE_ARCHIVE:-$lab/source/sqlite.tar.gz}"
if [[ -z "${MAILCRAWL_SQLITE_ARCHIVE:-}" ]]; then
    curl -fsSL --retry 3 https://www.sqlite.org/2026/sqlite-autoconf-3550000.tar.gz -o "$archive"
fi
printf '1d9c4569215c99f8e8e1c4a8aa405a89105de45bb1ce010a6bfba9dfa74049e8  %s\n' "$archive" | shasum -a 256 -c -
tar -xzf "$archive" -C "$sqlite/include" --strip-components 1 sqlite-autoconf-3550000/{sqlite3.c,sqlite3.h,sqlite3ext.h}
xcrun clang -O2 -fPIC -DSQLITE_ENABLE_FTS5 -DSQLITE_ENABLE_RTREE -DSQLITE_ENABLE_COLUMN_METADATA \
    -DSQLITE_ENABLE_MATH_FUNCTIONS -DSQLITE_THREADSAFE=1 -c "$sqlite/include/sqlite3.c" -o "$sqlite/sqlite3.o"
ar rcs "$sqlite/lib/libsqlite3.a" "$sqlite/sqlite3.o"
printf '3acd67cb4aff080c7050926fd3cf8227905fe5b7ee3829d8ee5024ab1283cf61  %s\n' "$project/../vec.tgz" | shasum -a 256 -c -
tar -xzf "$project/../vec.tgz" -C "$lab/source" sqlite-vec.c sqlite-vec.h
xcrun clang -O3 -fPIC -DSQLITE_CORE -DSQLITE_VEC_STATIC -DSQLITE_VEC_OMIT_FS -I"$sqlite/include" \
    -c "$lab/source/sqlite-vec.c" -o "$lab/link/sqlite-vec.o"
ar rcs "$lab/link/libsqlitevec.a" "$lab/link/sqlite-vec.o"
ln -s "$sqlite/lib/libsqlite3.a" "$lab/link/libsqlite3.a"
export LIBRARY_PATH="$lab/link"
export BLOOD_NO_VERDICT_CACHE=1
# The WAL stress test requires four distinct worker threads.
export BLOOD_THREADS=6
export MAILCRAWL_TEST_METALLIB="$lab/bin/mlx-swift_Cmlx.bundle/Contents/Resources/default.metallib"
blood --db "$lab/db" --frozen build mailcrawl.main --release -o "$lab/bin/mailcrawl"
(
    cd inference-cli
    blood --db "$lab/cli-db" --frozen build inference_cli.main --release -o "$lab/bin/inference-cli"
)
(
    cd embedding-helper
    blood --db "$lab/helper-db" --frozen build embedding_helper.main --release -o "$lab/bin/mailcrawl-embed"
    strip -S -x "$lab/bin/mailcrawl-embed"
    codesign -f -s - "$lab/bin/mailcrawl-embed"
)
for kind in dev release asan ubsan tsan; do
    if [[ "$kind" == dev ]]; then
        blood --db "$lab/db" --frozen test --timeout 120
    else
        blood --db "$lab/db" --frozen test "--$kind" --timeout 120
    fi
done
python3 -B "$project/verify-gmail.py" "$lab/bin/mailcrawl"
python3 -B "$project/verify-sources.py" "$lab/bin/mailcrawl"
python3 -B "$project/verify-byoc.py" "$lab/bin/mailcrawl"
"$project/ci/check-deployment.sh" "$lab/link/"*.a "$lab/bin/mailcrawl"
otool -L "$lab/bin/mailcrawl" | tee "$lab/linked.txt"
awk 'NR > 1 && $1 !~ "^/usr/lib/" && $1 !~ "^/System/Library/" { exit 1 }' "$lab/linked.txt"
if [[ "$mode" == --ci ]]; then
    python3 -B "$project/../mlx-vlm/test_worker.py"
    MAILCRAWL_MLX_MODEL="$model" "$project/verify-package.sh" "$lab/bin"
    if [[ -n "${MAILCRAWL_CI_ARCHIVE:-}" ]]; then
        "$project/package-native.sh" "$lab/bin" "$MAILCRAWL_CI_ARCHIVE"
    fi
    echo "Native package checks passed"
    if [[ -n "${MAILCRAWL_PST_MILLION_FIXTURES:-}" ]]; then
        [[ "$MAILCRAWL_PST_MILLION_FIXTURES" == /* && -d "$MAILCRAWL_PST_MILLION_FIXTURES" ]] || exit 2
        python3 -B "$project/verify-pst-million.py" "$lab/bin/mailcrawl" "$MAILCRAWL_PST_MILLION_FIXTURES"
    fi
    if [[ -n "${MAILCRAWL_PST_FIXTURES:-}" ]]; then
        [[ "$MAILCRAWL_PST_FIXTURES" == /* && -d "$MAILCRAWL_PST_FIXTURES" ]] || exit 2
        mkdir "$lab/oracle"
        python3 -B "$project/../pst-native/build.py" "$lab/oracle/pst" "$MAILCRAWL_PST_FIXTURES"
        python3 -B "$project/verify-pst-parity.py" "$lab/bin/mailcrawl" "$lab/oracle/pst" "$MAILCRAWL_PST_FIXTURES"
        python3 -B "$project/verify-pst.py" "$lab/bin/mailcrawl" "$MAILCRAWL_PST_FIXTURES"
        if [[ -f "$MAILCRAWL_PST_FIXTURES/stream-1x64.pst" ]]; then
            python3 -B "$project/verify-pst-stream.py" "$lab/bin/mailcrawl" "$MAILCRAWL_PST_FIXTURES"
        else
            echo "Large PST fixtures absent. Streaming scale check not run."
        fi
    else
        echo "No synthetic PST fixtures supplied. PST verification remains outstanding."
    fi
else
    "$project/verify-native.sh" "$lab/bin/mailcrawl"
    printf 'Verified %s/bin/mailcrawl\n' "$lab"
fi

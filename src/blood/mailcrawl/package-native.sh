#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
umask 077

usage() {
    printf 'Usage: %s LAB_BIN OUTPUT.tar.gz [SIGNING_IDENTITY]\n' "$0" >&2
    printf 'SIGNING_IDENTITY defaults to - (ad hoc); no notarization is performed.\n' >&2
    exit 2
}
[[ $# -ge 2 && $# -le 3 ]] || usage
[[ "$(uname -sm)" == 'Darwin arm64' ]] || { echo 'Requires macOS on Apple silicon' >&2; exit 1; }
input="$1"
output="$2"
identity="${3:--}"
[[ -n "$identity" && "$output" == *.tar.gz ]] || usage
[[ -x "$input/mailcrawl-gmail" && -f "$input/mailcrawl-gmail" && ! -L "$input/mailcrawl-gmail" && -x "$input/mailcrawl" && -f "$input/mlx-swift_Cmlx.bundle/Contents/Resources/default.metallib" ]] || {
    echo 'Input must contain mailcrawl and mlx-swift_Cmlx.bundle/Contents/Resources/default.metallib' >&2; exit 1;
}
[[ ! -L "$input/mailcrawl" && ! -L "$input/mlx-swift_Cmlx.bundle" && ! -L "$input/mlx-vlm" ]] || { echo 'Input must not be symlinks' >&2; exit 1; }
for file in worker.py encoder.py requirements-macos-arm64.txt; do
    [[ -f "$input/mlx-vlm/$file" && ! -L "$input/mlx-vlm/$file" && -s "$input/mlx-vlm/$file" ]] || {
        echo "Input must contain a nonempty regular mlx-vlm/$file" >&2; exit 1;
    }
done
[[ -z "$(find "$input/mlx-swift_Cmlx.bundle" -type l -print -quit)" ]] || { echo 'Bundle contains a symlink' >&2; exit 1; }
[[ "$(lipo -archs "$input/mailcrawl")" == arm64 ]] || { echo 'Expected an arm64-only executable' >&2; exit 1; }
mkdir_check="$(dirname "$output")"
[[ -d "$mkdir_check" && ! -e "$output" && ! -L "$output" ]] || { echo 'Output parent must exist and output must not exist' >&2; exit 1; }
output_dir="$(cd "$mkdir_check" && pwd -P)"
output="$output_dir/$(basename "$output")"
work="$(mktemp -d "$output_dir/.mailcrawl-package.XXXXXXXX")"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/stage/bin" "$work/home"
cp "$input/mailcrawl" "$input/mailcrawl-gmail" "$work/stage/bin/"
bundle=mlx-swift_Cmlx.bundle/Contents
mkdir -p "$work/stage/bin/$bundle/Resources"
for resource in Info.plist Resources/default.metallib; do
    [[ -f "$input/$bundle/$resource" && -s "$input/$bundle/$resource" ]] || exit 1
    cp "$input/$bundle/$resource" "$work/stage/bin/$bundle/$resource"
done
mkdir "$work/stage/bin/mlx-vlm"
cp "$input/mlx-vlm/worker.py" "$input/mlx-vlm/encoder.py" "$input/mlx-vlm/requirements-macos-arm64.txt" "$work/stage/bin/mlx-vlm/"
for binary in "$work/stage/bin/mailcrawl" "$work/stage/bin/mailcrawl-gmail"; do
    [[ "$(lipo -archs "$binary")" == arm64 ]] || exit 1
    otool -L "$binary" > "$work/linked.txt"
    awk 'NR > 1 && $1 !~ "^/usr/lib/" && $1 !~ "^/System/Library/" { print "Non-system dependency: " $1 > "/dev/stderr"; bad=1 } END { exit bad }' "$work/linked.txt"
done
for item in "$work/stage/bin/mailcrawl-gmail" "$work/stage/bin/mailcrawl" "$work/stage/bin/mlx-swift_Cmlx.bundle/Contents/Resources/default.metallib"; do
    LC_ALL=C strings "$item" > "$work/strings"
    # This exact path is the documented runtime decoder, not a build input.
    LC_ALL=C sed '\|^/opt/homebrew/bin/ffmpeg$|d' "$work/strings" > "$work/paths"
    if LC_ALL=C grep -Eq '/Users/|/Volumes/|/private/tmp/mailcrawl-p10\.[[:alnum:]]{7,}|/opt/homebrew/' "$work/paths"; then
        echo "Build path in $(basename "$item")" >&2
        exit 1
    fi
done
for binary in "$work/stage/bin/mailcrawl" "$work/stage/bin/mailcrawl-gmail"; do
    if [[ "$identity" == - ]]; then
        codesign --force --sign "$identity" "$binary"
    else
        codesign --force --sign "$identity" --options runtime --timestamp "$binary"
    fi
    codesign --verify --strict "$binary"
done
/usr/bin/env -i HOME="$work/home" PATH=/usr/bin:/bin "$work/stage/bin/mailcrawl" --help > "$work/help.txt"
[[ -s "$work/help.txt" ]] || { echo 'Empty help output' >&2; exit 1; }
source_dir="$(cd "$(dirname "$0")/.." && pwd -P)"
mkdir "$work/stage/notices"
cp "$source_dir"/LICENSE{,-CrawlKit,-OpenClaw,-sqlite-vec} "$work/stage/notices/"
cp "$source_dir"/licenses/{fmt-LICENSE,mlx-LICENSE,mlx-c-LICENSE,mlx-swift-LICENSE,nlohmann-json-LICENSE,metal-cpp-LICENSE,Blood-LICENSE,Blood-THIRD-PARTY-NOTICES.md,Blood-UNICODE-LICENSE.txt} "$work/stage/notices/"
COPYFILE_DISABLE=1 tar -C "$work/stage" -czf "$work/archive.tar.gz" bin notices
# A hard link refuses an existing destination, including a concurrent creator.
ln "$work/archive.tar.gz" "$output"
printf 'Created %s\n' "$output"
shasum -a 256 "$output"
printf 'Signature: %s; no notarization performed\n' "$identity"

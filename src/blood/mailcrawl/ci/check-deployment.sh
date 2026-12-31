#!/usr/bin/env bash
set -euo pipefail
for object in "$@"; do
    xcrun otool -arch arm64 -l "$object" | awk -v file="$object" '
        $1 == "minos" {
            found++
            print file, "minos", $2
            split($2, v, ".")
            if (v[1] > 15 || (v[1] == 15 && (v[2]+0 || v[3]+0))) bad=1
        }
        END {exit (!found || bad)}
    '
done

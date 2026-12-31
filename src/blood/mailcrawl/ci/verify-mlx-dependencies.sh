#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
root="$(mktemp -d /private/tmp/mailcrawl-p10.XXXXXXXX)"
trap 'rm -rf -- "$root"' EXIT
python3.12 -m pip download --only-binary=:all: --no-deps --require-hashes \
    -r packaging/requirements-mlx-vlm.lock --dest "$root/wheels"
python3.12 packaging/provision-mlx-vlm.py --python "$(command -v python3.12)" \
    --wheelhouse "$root/wheels" --destination "$root/environment"
if [[ "${MAILCRAWL_VERIFY_METAL:-0}" == 1 ]]; then
    "$root/environment/bin/python" -I -B ci/verify-metal.py
fi
if [[ "${MAILCRAWL_VERIFY_METAL:-0}" == 1 && -n "${PACKAGE_SHA:-}" ]]; then
    archive="$GITHUB_WORKSPACE/runtime.tar.gz"
    [[ "$PACKAGE_SHA" =~ ^[a-f0-9]{64}$ ]]
    printf '%s  %s\n' "$PACKAGE_SHA" "$archive" | shasum -a 256 -c -
    tar -C "$root" -xzf "$archive"
    mkdir "$root/model"
    base=https://huggingface.co/mlx-community/embeddinggemma-2-8bit/resolve/7505ef2f8ddef45efef6d060865f27989b3c9cec
    for file in config.json model.safetensors model.safetensors.index.json preprocessor_config.json processor_config.json tokenizer.json tokenizer_config.json; do
        curl --fail --silent --show-error --location --retry 2 --max-time 180 "$base/$file" -o "$root/model/$file"
    done
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 "$root/environment/bin/python" -I -B ci/verify-metal-package.py "$root/bin/mailcrawl" "$root/model"
fi

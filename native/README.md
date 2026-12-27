# Native text and image embeddings

`mailcrawl-mlx` is an optional macOS 26+ Apple Silicon worker. It loads a local EmbeddingGemma 2 snapshot and serves newline-delimited JSON over stdin and stdout. It performs text and image inference with MLX in the Swift process. The MailCrawl CLI and archive still use Python. It does not download the model or use credentials.

Use Xcode with Swift 6.4 and the Metal toolchain. The pinned MLX package requires Swift 6.3 or later. Swift Build compiles the shaders and places the resource bundles next to the executable. Keep those bundles with the executable.

```sh
cd native
xcrun swift build -c release -j 3 --build-system swiftbuild --disable-automatic-resolution
.build/release/mailcrawl-mlx /absolute/path/to/local/snapshot
```

The snapshot must have the verified configuration, tokenizer and `model.safetensors` from `google/embeddinggemma-2` revision `914f7f89142e33e77833254d9c9b90c3cef7303b`. The worker hashes these files before loading. SwiftPM dependencies are pinned by `Package.resolved`. No model data is included in the repository.

Each request contains a nonempty `texts` array with at most 32 already-prefixed strings and a `max_tokens` integer from 1 to 2048. Each UTF-8 string is at most 131072 bytes and each JSON line is at most 11200000 bytes. The worker embeds texts sequentially and returns normalized 768-dimensional vectors in order with profile `swift-mlx-eg2-v1`. A request may opt into token ID output with `debug_tokens: true`. Use that only for synthetic verification. Input text is never included in an error or diagnostic.

```json
{"texts":["task: search result | query: synthetic"],"max_tokens":512}
```

An image request carries `image` as base64 encoded PNG and `max_tokens`, without `texts`. Image input is limited to 8 MiB, 8192 pixels on either side and 16 megapixels. The image encoder loads on first use and retains a separate model alongside the text model. The image path is experimental. The synthetic PNG test checks the vector length and unit norm. Numerical agreement with a reference image encoder remains unverified. Every caller must record and check the execution profile and model space before using vectors. Matching dimensions do not establish compatibility. CPU and Python MLX backends remain available separately.

## Test a local build

From the repository root, set the two paths and run the worker checks against synthetic text and images.

```sh
export MAILCRAWL_SWIFT_MLX="$PWD/native/.build/release/mailcrawl-mlx"
export MAILCRAWL_SWIFT_MODEL=/absolute/path/to/local/snapshot
python3 -m unittest discover -s native/tests -v
```

This branch provides the standalone worker. MailCrawl does not select it automatically or migrate existing indexes.

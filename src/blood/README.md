# Native MailCrawl

[Build and verify the Blood executable](mailcrawl/README.md) on Apple silicon. Use disposable archives with synthetic data. Historical CLI comparisons use a separate Python snapshot.

The [application](mailcrawl/) and [model worker](mailcrawl/inference-native/) ship together. Blood owns the request protocol, MIME handling, indexing, SQLite transactions, local embeddings and Knowledge exports. Native libraries supply SQLite, sqlite-vec, MLX, image and Unicode primitives. Model weights stay local. The [package manifest](mailcrawl/package.blood) pins [CrawlKit Blood Edition](https://github.com/TheAngryPit/crawlkit-blood-edition).

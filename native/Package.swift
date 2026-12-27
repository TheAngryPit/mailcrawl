// swift-tools-version: 6.2
import PackageDescription
let package = Package(name: "MailCrawlMLX", platforms: [.macOS(.v26)],
    products: [.executable(name: "mailcrawl-mlx", targets: ["MailCrawlMLX"])],
    dependencies: [
        .package(url: "https://github.com/ml-explore/mlx-swift-lm", revision: "e1862000dc1abe22317b907bf56ca84e1d23ee01", traits: []),
        .package(url: "https://github.com/ml-explore/mlx-swift", exact: "0.33.1"),
        .package(url: "https://github.com/huggingface/swift-transformers", exact: "1.4.0")
    ],
    targets: [.executableTarget(name: "MailCrawlMLX", dependencies: [
        .product(name: "MLX", package: "mlx-swift"),
        .product(name: "MLXLMCommon", package: "mlx-swift-lm"),
        .product(name: "MLXVLM", package: "mlx-swift-lm"),
        .product(name: "Tokenizers", package: "swift-transformers")], path: "Sources/MailCrawlMLX")])

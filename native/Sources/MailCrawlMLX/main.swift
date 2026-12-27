import CryptoKit
import Darwin
import Foundation
import MLX
import MLXLMCommon
import MLXVLM
import Tokenizers

private let hashes = [
    "config.json": "b8f1e9931b57fbc054acdb445c41765d55b0074c58d145fa82839941ad1b5bb3",
    "tokenizer.json": "4d777ef5bdc1aa36227abdfb77c3e49e7b9c892d16e1b6bda41c393504828be4",
    "tokenizer_config.json": "17bd5d6e9364ca49a534e1502076593317c298d4a663623091ed45388f004874",
    "model.safetensors": "197a32965d4b1105faf060417baa899e193fb73cd401f42ec9295234d5553d79",
    "preprocessor_config.json": "ea2ae257e901064abdd98dceb19f2b0da06af600bed15e0f99f5c85c37ee9d78",
    "processor_config.json": "168f6a08522f3ce5dea596d94d003af2fd691742d4f41fe1f9d8cce76bfbf69c"
]
private struct Request: Decodable {
    let texts: [String]?
    let image: String?
    let max_tokens: Int
    let debug_tokens: Bool?
}
private struct Response: Encodable {
    let vectors: [[Float]]?
    let profile: String
    let tokens: [[Int]]?
    let error: String?
}
private let profile = "swift-mlx-eg2-v1"
private func send(_ response: Response) throws {
    let data = try JSONEncoder().encode(response)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data([10]))
}
private func verify(_ directory: URL) throws {
    let names = try FileManager.default.contentsOfDirectory(atPath: directory.path)
    guard names.filter({ $0.hasSuffix(".safetensors") }) == ["model.safetensors"],
          !names.contains("model.safetensors.index.json") else {
        throw CocoaError(.fileReadCorruptFile)
    }
    for (name, expected) in hashes {
        let file = directory.appendingPathComponent(name)
        let attributes = try FileManager.default.attributesOfItem(atPath: file.path)
        guard attributes[.type] as? FileAttributeType == .typeRegular else { throw CocoaError(.fileReadCorruptFile) }
        let handle = try FileHandle(forReadingFrom: file)
        defer { try? handle.close() }
        var digest = SHA256()
        while let chunk = try handle.read(upToCount: 1024 * 1024), !chunk.isEmpty { digest.update(data: chunk) }
        guard digest.finalize().map({ String(format: "%02x", $0) }).joined() == expected else {
            throw CocoaError(.fileReadCorruptFile)
        }
    }
}
private func run() async throws {
    guard CommandLine.arguments.count == 2, CommandLine.arguments[1].hasPrefix("/") else {
        throw CocoaError(.coderInvalidValue)
    }
    let modelDirectory = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
    try verify(modelDirectory)
    Memory.cacheLimit = 256 * 1024 * 1024
    let config = try JSONDecoder().decode(EmbeddingGemma2Configuration.self,
        from: Data(contentsOf: modelDirectory.appendingPathComponent("config.json")))
    let tokenizer = try await AutoTokenizer.from(modelFolder: modelDirectory)
    let model = EmbeddingGemma2(config)
    try await loadWeights(modelDirectory: modelDirectory, model: model)
    try verify(modelDirectory)
    var imageEncoder: EmbeddingGemma2Embedding?
    func process(_ data: Data) async throws {
        guard let fields = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              Set(fields.keys).isSubset(of: ["texts", "image", "max_tokens", "debug_tokens"]) else {
            throw CocoaError(.coderInvalidValue)
        }
        let input = try JSONDecoder().decode(Request.self, from: data)
        guard (1...2048).contains(input.max_tokens) else { throw CocoaError(.coderInvalidValue) }
        if let encodedImage = input.image {
            guard input.texts == nil, input.debug_tokens != true else { throw CocoaError(.coderInvalidValue) }
            let image = try checkedPNG(encodedImage)
            if imageEncoder == nil {
                try verify(modelDirectory)
                let loaded = try await EmbeddingGemma2Embedding(modelDirectory: modelDirectory,
                    tokenizerLoader: LocalTokenizerLoader(), loadVision: true, loadAudio: false)
                try verify(modelDirectory)
                imageEncoder = loaded
            }
            guard let imageEncoder else { throw CocoaError(.coderInvalidValue) }
            let values = try await imageEncoder.embed(.init([.image(.ciImage(image))]), task: .none)
            guard values.count == 768 && values.allSatisfy(\.isFinite) else { throw CocoaError(.coderInvalidValue) }
            try send(Response(vectors: [values], profile: profile, tokens: nil, error: nil))
            return
        }
        guard let texts = input.texts, (1...32).contains(texts.count),
              texts.allSatisfy({ $0.utf8.count <= 131_072 }) else { throw CocoaError(.coderInvalidValue) }
        var vectors = [[Float]]()
        var tokenRows = [[Int]]()
        for text in texts {
            let ids = Array(tokenizer.encode(text: text, addSpecialTokens: true).prefix(input.max_tokens))
            guard !ids.isEmpty else { throw CocoaError(.coderInvalidValue) }
            let output = model.embed(inputIds: MLXArray(ids.map(Int32.init))[.newAxis], attentionMask: nil).asType(.float32)
            try MLX.checkedEval(output)
            var values = output.asArray(Float.self)
            guard values.count == 768 && values.allSatisfy(\.isFinite) else { throw CocoaError(.coderInvalidValue) }
            let norm = sqrt(values.reduce(Double.zero) { $0 + Double($1) * Double($1) })
            guard norm.isFinite && norm > 0 else { throw CocoaError(.coderInvalidValue) }
            values = values.map { Float(Double($0) / norm) }
            vectors.append(values)
            if input.debug_tokens == true { tokenRows.append(ids) }
        }
        try send(Response(vectors: vectors, profile: profile, tokens: input.debug_tokens == true ? tokenRows : nil, error: nil))
    }
    var buffer = Data()
    var bytes = [UInt8](repeating: 0, count: 4096)
    while true {
        let count = Darwin.read(STDIN_FILENO, &bytes, bytes.count)
        if count == 0 { break }
        if count < 0 {
            if errno == EINTR { continue }
            throw CocoaError(.fileReadUnknown)
        }
        var chunk = bytes[..<count]
        while let newline = chunk.firstIndex(of: 10) {
            buffer.append(contentsOf: chunk[..<newline])
            guard buffer.count <= 11_200_000 else { throw CocoaError(.coderInvalidValue) }
            do { try await process(buffer) }
            catch { try send(Response(vectors: nil, profile: profile, tokens: nil, error: "invalid_request")) }
            buffer.removeAll(keepingCapacity: true)
            chunk = chunk[(newline + 1)...]
        }
        buffer.append(contentsOf: chunk)
        guard buffer.count <= 11_200_000 else { throw CocoaError(.coderInvalidValue) }
    }
    guard buffer.isEmpty else { throw CocoaError(.coderInvalidValue) }
}
do { try await run() }
catch {
    FileHandle.standardError.write(Data("mailcrawl-mlx failed\n".utf8))
    exit(2)
}

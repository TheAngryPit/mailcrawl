import Foundation
import Network
import Security
import Darwin

struct IMAPFailure: Error {}
struct IMAPBinding: Codable, Equatable {
    let host: String
    let folder: String
    let username: String
}
private struct IMAPConfig: Decodable { let host: String; let folder: String; let username: String? }
private let imapPasswordService = "com.mailcrawl.imap-password"
private let imapBindingService = "com.mailcrawl.imap-binding"
private let imapBatchBytes = 128 * 1024 * 1024

func imapParseBinding(_ data: Data, email: String) throws -> IMAPBinding {
    let config = try JSONDecoder().decode(IMAPConfig.self, from: data)
    let host = config.host.lowercased()
    let labels = host.split(separator: ".", omittingEmptySubsequences: false)
    guard !email.isEmpty, email.utf8.count <= 320, labels.count >= 2, host.utf8.count <= 253, labels.last!.utf8.contains(where: { (97...122).contains($0) }),
          labels.allSatisfy({ !$0.isEmpty && $0.count <= 63 && $0.first != "-" && $0.last != "-" && $0.utf8.allSatisfy({ (97...122).contains($0) || (48...57).contains($0) || $0 == 45 }) }),
          !["gmail.com", "googlemail.com", "google.com", "googleapis.com"].contains(where: { host == $0 || host.hasSuffix("." + $0) }) else { throw IMAPFailure() }
    let username = config.username ?? email
    guard !username.isEmpty, !config.folder.isEmpty, username.utf8.count <= 1024, config.folder.utf8.count <= 1024,
          [username, config.folder].allSatisfy({ $0.utf8.allSatisfy { $0 >= 32 && $0 <= 126 } }) else { throw IMAPFailure() }
    return IMAPBinding(host: host, folder: config.folder, username: username)
}
private func imapQuote(_ text: String) throws -> String {
    guard !text.isEmpty, text.utf8.allSatisfy({ $0 >= 32 && $0 <= 126 }) else { throw IMAPFailure() }
    return "\"" + text.replacingOccurrences(of: "\\", with: "\\\\").replacingOccurrences(of: "\"", with: "\\\"") + "\""
}
private func imapKeychain(_ service: String, _ email: String) throws -> Data? {
    let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: email.lowercased(), kSecReturnData as String: true, kSecMatchLimit as String: kSecMatchLimitOne]
    var result: CFTypeRef?
    let status = SecItemCopyMatching(query as CFDictionary, &result)
    if status == errSecItemNotFound { return nil }
    guard status == errSecSuccess, let value = result as? Data else { throw IMAPFailure() }
    return value
}
private func imapPassword(_ email: String) throws -> String {
    guard let data = try imapKeychain(imapPasswordService, email), let password = String(data: data, encoding: .utf8), !password.isEmpty else { throw IMAPFailure() }
    _ = try imapQuote(password)
    return password
}
private func imapStoredBinding(_ email: String) throws -> IMAPBinding? {
    guard let data = try imapKeychain(imapBindingService, email) else { return nil }
    return try JSONDecoder().decode(IMAPBinding.self, from: data)
}
private func imapSaveBinding(_ binding: IMAPBinding, email: String) throws {
    let data = try JSONEncoder().encode(binding)
    let item: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: imapBindingService, kSecAttrAccount as String: email.lowercased(), kSecValueData as String: data, kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly]
    let status = SecItemAdd(item as CFDictionary, nil)
    if status == errSecDuplicateItem { guard try imapStoredBinding(email) == binding else { throw IMAPFailure() } }
    else if status != errSecSuccess { throw IMAPFailure() }
}

final class IMAPConnection {
    private let connection: NWConnection?
    private var script: Data?
    private(set) var sentCommands: [String] = []
    private let queue = DispatchQueue(label: "com.mailcrawl.imap")
    private var buffer = Data()
    private var tag = 0
    init(host: String) throws {
        let connection = NWConnection(host: NWEndpoint.Host(host), port: 993, using: .tls)
        self.connection = connection
        self.script = nil
        let semaphore = DispatchSemaphore(value: 0)
        let lock = NSLock()
        var ready = false
        connection.stateUpdateHandler = { state in
            switch state {
            case .ready: lock.lock(); ready = true; lock.unlock(); semaphore.signal()
            case .failed, .cancelled: semaphore.signal()
            default: break
            }
        }
        connection.start(queue: queue)
        guard semaphore.wait(timeout: .now() + 30) == .success else { connection.cancel(); throw IMAPFailure() }
        lock.lock(); let connected = ready; lock.unlock()
        guard connected else { connection.cancel(); throw IMAPFailure() }
        let greeting = try line()
        guard greeting.uppercased().hasPrefix("* OK ") else { throw IMAPFailure() }
    }
    init(script: Data) throws {
        self.connection = nil
        self.script = script
        guard try line().uppercased().hasPrefix("* OK ") else { throw IMAPFailure() }
    }
    deinit { connection?.cancel() }
    private func receive() throws {
        if let source = script {
            guard !source.isEmpty else { throw IMAPFailure() }
            buffer.append(source.prefix(4096)); script = Data(source.dropFirst(min(4096, source.count))); return
        }
        guard let connection else { throw IMAPFailure() }
        let semaphore = DispatchSemaphore(value: 0)
        let lock = NSLock()
        var result: Data?
        connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) { data, _, _, error in
            lock.lock(); if error == nil { result = data }; lock.unlock(); semaphore.signal()
        }
        guard semaphore.wait(timeout: .now() + 30) == .success else { connection.cancel(); throw IMAPFailure() }
        lock.lock(); let data = result; lock.unlock()
        guard let data, !data.isEmpty else { throw IMAPFailure() }
        buffer.append(data)
    }
    private func line() throws -> String {
        while true {
            if let range = buffer.range(of: Data([13, 10])) {
                guard range.lowerBound - buffer.startIndex <= 65536, let value = String(data: buffer[..<range.lowerBound], encoding: .utf8) else { throw IMAPFailure() }
                buffer.removeSubrange(..<range.upperBound)
                return value
            }
            guard buffer.count <= 65536 else { throw IMAPFailure() }
            try receive()
        }
    }
    private func bytes(_ count: Int) throws -> Data {
        guard count >= 0, count <= imapBatchBytes else { throw IMAPFailure() }
        while buffer.count < count { try receive() }
        let value = Data(buffer.prefix(count)); buffer.removeFirst(count); return value
    }
    func command(_ value: String, maxLiteral: Int = 0) throws -> (lines: [String], literal: Data?) {
        tag += 1
        let name = "M\(tag)"
        let data = Data("\(name) \(value)\r\n".utf8)
        if let connection {
            let semaphore = DispatchSemaphore(value: 0)
            let lock = NSLock(); var sent = false
            connection.send(content: data, completion: .contentProcessed { error in lock.lock(); sent = error == nil; lock.unlock(); semaphore.signal() })
            guard semaphore.wait(timeout: .now() + 30) == .success else { connection.cancel(); throw IMAPFailure() }
            lock.lock(); let success = sent; lock.unlock()
            guard success else { throw IMAPFailure() }
        } else {
            sentCommands.append(value)
        }
        var lines: [String] = []; var literal: Data?; var total = 0
        while true {
            let response = try line(); total += response.utf8.count
            guard total <= 1_048_576, lines.count < 10000 else { throw IMAPFailure() }
            if response.hasPrefix(name + " ") {
                let upper = response.uppercased()
                guard upper == name + " OK" || upper.hasPrefix(name + " OK ") else { throw IMAPFailure() }
                return (lines, literal)
            }
            guard !response.uppercased().hasPrefix("* BYE") else { throw IMAPFailure() }
            lines.append(response)
            if response.hasSuffix("}"), let open = response.lastIndex(of: "{"), let count = Int(response[response.index(after: open)..<response.index(before: response.endIndex)]) {
                guard literal == nil, count <= maxLiteral, count >= 0 else { throw IMAPFailure() }
                literal = try bytes(count)
            }
        }
    }
}
private func imapOpen(_ binding: IMAPBinding, password: String) throws -> IMAPConnection {
    let connection = try IMAPConnection(host: binding.host)
    _ = try connection.command("LOGIN \(imapQuote(binding.username)) \(imapQuote(password))")
    _ = try connection.command("EXAMINE \(imapQuote(binding.folder))")
    return connection
}
func imapLogin(email: String, clientFile: String, persist: Bool = true) throws {
    let binding = try imapParseBinding(Data(contentsOf: URL(fileURLWithPath: clientFile)), email: email)
    if let existing = try imapStoredBinding(email), existing != binding { throw IMAPFailure() }
    let connection = try imapOpen(binding, password: imapPassword(email))
    _ = connection
    if persist { try imapSaveBinding(binding, email: email) }
}
func imapSearchUIDs(_ lines: [String]) throws -> [UInt32] {
    let matches = lines.filter { $0.uppercased() == "* SEARCH" || $0.uppercased().hasPrefix("* SEARCH ") }
    guard matches.count == 1 else { throw IMAPFailure() }
    let values = matches[0].split(separator: " ").dropFirst(2)
    guard values.count <= 10000 else { throw IMAPFailure() }
    var result: [UInt32] = []; var seen: Set<UInt32> = []
    for value in values { guard let uid = UInt32(value), uid > 0, seen.insert(uid).inserted else { throw IMAPFailure() }; result.append(uid) }
    return result
}
func imapMetadata(_ lines: [String], uid: UInt32) throws -> (Date, Int) {
    let uidPattern = "(?i)(?:\\(| )UID \(uid)(?= |\\))"
    let candidates = lines.filter { $0.range(of: #"^\* [0-9]+ FETCH \("#, options: [.regularExpression, .caseInsensitive]) != nil && $0.hasSuffix(")") && $0.range(of: uidPattern, options: .regularExpression) != nil }
    guard candidates.count == 1 else { throw IMAPFailure() }
    let line = candidates[0]
    func field(_ pattern: String) throws -> String {
        let regex = try NSRegularExpression(pattern: pattern, options: [.caseInsensitive])
        let matches = regex.matches(in: line, range: NSRange(line.startIndex..., in: line))
        guard matches.count == 1, let range = Range(matches[0].range(at: 1), in: line) else { throw IMAPFailure() }
        return String(line[range])
    }
    let foundUID = try field(#"(?:\(| )UID ([0-9]+)(?= |\))"#)
    let rawDate = try field(#"(?:\(| )INTERNALDATE "([^"]+)"(?= |\))"#)
    let rawSize = try field(#"(?:\(| )RFC822\.SIZE ([0-9]+)(?= |\))"#)
    let formatter = DateFormatter(); formatter.locale = Locale(identifier: "en_US_POSIX"); formatter.dateFormat = "d-MMM-yyyy HH:mm:ss Z"
    guard UInt32(foundUID) == uid, let date = formatter.date(from: rawDate), let size = Int(rawSize), size >= 0, size <= imapBatchBytes else { throw IMAPFailure() }
    return (date, size)
}
func imapSearchDates(since: Int, until: Int) throws -> String {
    guard since >= 0, until > since, until <= 253402127999 else { throw IMAPFailure() }
    let formatter = DateFormatter(); formatter.locale = Locale(identifier: "en_US_POSIX"); formatter.timeZone = TimeZone(secondsFromGMT: 0); formatter.dateFormat = "d-MMM-yyyy"
    let start = formatter.string(from: Date(timeIntervalSince1970: TimeInterval(since - 86400)))
    let end = formatter.string(from: Date(timeIntervalSince1970: TimeInterval(until - 1) + 172800))
    return "SINCE \(start) BEFORE \(end)"
}
func imapCollect(connection: IMAPConnection, since: Int, until: Int) throws -> [Data] {
    let dates = try imapSearchDates(since: since, until: until)
    let uids = try imapSearchUIDs(connection.command("UID SEARCH \(dates)").lines)
    var selected: [(UInt32, Int)] = []; var total = 0
    for offset in stride(from: 0, to: uids.count, by: 100) {
        let chunk = Array(uids[offset..<min(offset + 100, uids.count)])
        let uidSet = chunk.map(String.init).joined(separator: ",")
        let lines = try connection.command("UID FETCH \(uidSet) (UID INTERNALDATE RFC822.SIZE)").lines
        for uid in chunk {
            let (date, size) = try imapMetadata(lines, uid: uid)
            if date.timeIntervalSince1970 >= Double(since) && date.timeIntervalSince1970 < Double(until) {
                guard selected.count < 100, size <= imapBatchBytes - total else { throw IMAPFailure() }; total += size; selected.append((uid, size))
            }
        }
    }
    var messages: [Data] = []
    for (uid, size) in selected {
        let result = try connection.command("UID FETCH \(uid) (UID BODY.PEEK[])", maxLiteral: size)
        guard let body = result.literal, body.count == size,
              result.lines.joined(separator: " ").range(of: "(?i)\\bUID \(uid)(?: |\\))", options: .regularExpression) != nil,
              result.lines.contains(where: { $0.uppercased().contains("BODY[] {") }) else { throw IMAPFailure() }
        messages.append(body)
    }
    return messages
}
func imapRead(email: String, since: Int, until: Int, directory: String) throws -> Int {
    guard since >= 0, until > since, until <= 253402214399, let binding = try imapStoredBinding(email) else { throw IMAPFailure() }
    let connection = try imapOpen(binding, password: imapPassword(email))
    let messages = try imapCollect(connection: connection, since: since, until: until)
    let fd = open(directory, O_RDONLY | O_DIRECTORY | O_NOFOLLOW)
    guard fd >= 0 else { throw IMAPFailure() }; defer { close(fd) }
    var info = stat()
    guard fstat(fd, &info) == 0, info.st_uid == getuid(), (info.st_mode & 0o077) == 0 else { throw IMAPFailure() }
    var written: [String] = []
    do {
        for (index, message) in messages.enumerated() {
            let name = "\(index).eml"
            let out = openat(fd, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)
            guard out >= 0 else { throw IMAPFailure() }
            written.append(name)
            var failure = false
            message.withUnsafeBytes { bytes in
                var offset = 0
                while offset < bytes.count {
                    let n = write(out, bytes.baseAddress!.advanced(by: offset), bytes.count - offset)
                    if n <= 0 { failure = true; break }; offset += n
                }
            }
            if close(out) != 0 { failure = true }
            if failure { throw IMAPFailure() }
        }
    } catch { for name in written { _ = unlinkat(fd, name, 0) }; throw error }
    return messages.count
}

import Foundation
import AppKit
import Security
import Darwin

private struct MicrosoftError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}
private func msError(_ message: String) -> MicrosoftError { MicrosoftError(message: message) }
private let msScopes = Set(["mail.read", "user.read", "offline_access"])
private let msService = "com.mailcrawl.microsoft-oauth"
private let msBase = "https://graph.microsoft.com/v1.0"
private let msLimit = 128 * 1024 * 1024

struct MicrosoftClient: Codable {
    let clientID: String
    enum CodingKeys: String, CodingKey { case clientID = "client_id" }
}
struct MicrosoftToken: Decodable {
    let accessToken: String
    let refreshToken: String?
    let tokenType: String
    let scope: String?
    enum CodingKeys: String, CodingKey { case accessToken = "access_token", refreshToken = "refresh_token", tokenType = "token_type", scope }
}
private struct MicrosoftGrant: Codable { let client: MicrosoftClient; let refreshToken: String }

private func microsoftValidateClientID(_ id: String) throws -> MicrosoftClient {
    guard let uuid = UUID(uuidString: id), id.count == 36,
          uuid.uuidString.caseInsensitiveCompare(id) == .orderedSame,
          uuid.uuidString != "00000000-0000-0000-0000-000000000000" else {
        throw msError("Invalid Microsoft client ID")
    }
    return MicrosoftClient(clientID: id)
}
func microsoftParseClient(_ data: Data) throws -> MicrosoftClient {
    let client = try JSONDecoder().decode(MicrosoftClient.self, from: data)
    return try microsoftValidateClientID(client.clientID)
}
func microsoftClient(source: String) throws -> MicrosoftClient {
    if source.hasPrefix("public:") {
        return try microsoftValidateClientID(String(source.dropFirst("public:".count)))
    }
    return try microsoftParseClient(Data(contentsOf: URL(fileURLWithPath: source)))
}
func microsoftValidateToken(_ token: MicrosoftToken) throws {
    let scopes = Set((token.scope ?? "").split(whereSeparator: { $0.isWhitespace }).map { $0.lowercased() })
    // Microsoft may report resource-qualified Graph permissions and OIDC defaults.
    let normalized = Set(scopes.map { $0.hasPrefix("https://graph.microsoft.com/") ? String($0.dropFirst("https://graph.microsoft.com/".count)) : $0 })
    guard !token.accessToken.isEmpty, token.tokenType.lowercased() == "bearer",
          normalized.contains("mail.read"), normalized.contains("user.read"),
          normalized.isSubset(of: msScopes.union(["openid", "profile", "email"])) else { throw msError("Unexpected Microsoft token scope") }
}
func microsoftValidateProfile(_ data: Data, email: String) throws {
    guard !email.isEmpty, let profile = try JSONSerialization.jsonObject(with: data) as? [String: Any],
          let mail = profile["mail"] as? String, mail.caseInsensitiveCompare(email) == .orderedSame else {
        throw msError("Microsoft mailbox does not match the requested account")
    }
}

private final class MicrosoftReply: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private var data = Data()
    private var accepted = false
    private var overflow = false
    private let done = DispatchSemaphore(value: 0)
    private let limit: Int
    init(limit: Int) { self.limit = limit }
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive chunk: Data) {
        guard chunk.count <= limit - data.count else { overflow = true; dataTask.cancel(); return }
        data.append(chunk)
    }
    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        accepted = error == nil && !overflow && (task.response as? HTTPURLResponse)?.statusCode == 200
        done.signal()
    }
    func send(_ request: URLRequest) throws -> Data {
        guard request.url?.scheme == "https", ["graph.microsoft.com", "login.microsoftonline.com"].contains(request.url?.host ?? "") else { throw msError("Invalid Microsoft endpoint") }
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil; config.httpCookieStorage = nil
        config.timeoutIntervalForRequest = 30; config.timeoutIntervalForResource = 35
        let session = URLSession(configuration: config, delegate: self, delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        session.dataTask(with: request).resume()
        guard done.wait(timeout: .now() + 38) == .success, accepted else { throw msError("Microsoft request failed, timed out, or exceeded its limit") }
        return data
    }
}
private func msSend(_ request: URLRequest, limit: Int) throws -> Data { try MicrosoftReply(limit: limit).send(request) }
private func msExchange(_ fields: [(String, String)]) throws -> MicrosoftToken {
    var request = URLRequest(url: URL(string: "https://login.microsoftonline.com/common/oauth2/v2.0/token")!)
    request.httpMethod = "POST"
    request.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
    request.httpBody = form(fields)
    let token = try JSONDecoder().decode(MicrosoftToken.self, from: msSend(request, limit: 1_048_576))
    try microsoftValidateToken(token)
    return token
}
private func msProfile(_ token: String, email: String) throws {
    var request = URLRequest(url: URL(string: msBase + "/me?$select=mail")!)
    request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
    try microsoftValidateProfile(msSend(request, limit: 1_048_576), email: email)
}
private func msQuery(_ email: String) -> [String: Any] {
    [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: msService, kSecAttrAccount as String: email.lowercased()]
}
private func msSave(_ grant: MicrosoftGrant, email: String) throws {
    let data = try JSONEncoder().encode(grant)
    let query = msQuery(email)
    let status = SecItemUpdate(query as CFDictionary, [kSecValueData as String: data, kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly] as CFDictionary)
    if status == errSecItemNotFound {
        var item = query; item[kSecValueData as String] = data; item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        guard SecItemAdd(item as CFDictionary, nil) == errSecSuccess else { throw msError("Could not save Microsoft credentials") }
    } else if status != errSecSuccess { throw msError("Could not update Microsoft credentials") }
}
private func msLoad(_ email: String) throws -> MicrosoftGrant {
    var query = msQuery(email); query[kSecReturnData as String] = true; query[kSecMatchLimit as String] = kSecMatchLimitOne
    var value: CFTypeRef?
    guard SecItemCopyMatching(query as CFDictionary, &value) == errSecSuccess, let data = value as? Data else { throw msError("No Microsoft credentials for this account; sign in first") }
    return try JSONDecoder().decode(MicrosoftGrant.self, from: data)
}
func microsoftAuthURL(client: MicrosoftClient, email: String, port: UInt16, verifier: String, state: String, persist: Bool) throws -> (url: URL, redirect: String, scopes: String) {
    guard port > 0, !email.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
          !verifier.isEmpty, !state.isEmpty else { throw msError("Invalid Microsoft authorization request") }
    let scopes = persist ? "Mail.Read User.Read offline_access" : "Mail.Read User.Read"
    let redirect = "http://localhost:\(port)/oauth2callback"
    var url = URLComponents(string: "https://login.microsoftonline.com/common/oauth2/v2.0/authorize")!
    url.queryItems = [URLQueryItem(name: "client_id", value: client.clientID), URLQueryItem(name: "response_type", value: "code"), URLQueryItem(name: "redirect_uri", value: redirect), URLQueryItem(name: "response_mode", value: "query"), URLQueryItem(name: "scope", value: scopes), URLQueryItem(name: "login_hint", value: email), URLQueryItem(name: "state", value: state), URLQueryItem(name: "code_challenge", value: challenge(verifier)), URLQueryItem(name: "code_challenge_method", value: "S256")]
    guard let browserURL = url.url else { throw msError("Invalid Microsoft authorization request") }
    return (browserURL, redirect, scopes)
}
func microsoftLogin(email: String, clientFile: String, persist: Bool = true) throws {
    let client = try microsoftClient(source: clientFile)
    let verifier = try randomURLSafe(32), state = try randomURLSafe(32)
    let (fd, port) = try listener(); defer { close(fd) }
    let request = try microsoftAuthURL(client: client, email: email, port: port, verifier: verifier, state: state, persist: persist)
    guard NSWorkspace.shared.open(request.url) else { throw msError("Could not open browser for Microsoft sign-in") }
    let code = try receiveCode(fd, state: state)
    let token = try msExchange([("client_id", client.clientID), ("code", code), ("redirect_uri", request.redirect), ("grant_type", "authorization_code"), ("code_verifier", verifier), ("scope", request.scopes)])
    try msProfile(token.accessToken, email: email)
    guard persist else { return }
    guard let refresh = token.refreshToken, !refresh.isEmpty else { throw msError("Microsoft did not provide a refresh token") }
    try msSave(MicrosoftGrant(client: client, refreshToken: refresh), email: email)
}
private func msToken(email: String) throws -> String {
    let grant = try msLoad(email)
    let token = try msExchange([("client_id", grant.client.clientID), ("refresh_token", grant.refreshToken), ("grant_type", "refresh_token"), ("scope", "Mail.Read User.Read offline_access")])
    try msProfile(token.accessToken, email: email)
    try msSave(MicrosoftGrant(client: grant.client, refreshToken: token.refreshToken.flatMap { $0.isEmpty ? nil : $0 } ?? grant.refreshToken), email: email)
    return token.accessToken
}

struct MicrosoftReader {
    let send: (URLRequest, Int) throws -> Data
    func read(token: String, since: Int, until: Int, directory: String) throws -> Int {
        guard since >= 0, until > since else { throw msError("Invalid Microsoft date range") }
        let formatter = ISO8601DateFormatter()
        let start = formatter.string(from: Date(timeIntervalSince1970: TimeInterval(since)))
        let end = formatter.string(from: Date(timeIntervalSince1970: TimeInterval(until)))
        var components = URLComponents(string: msBase + "/me/messages")!
        components.queryItems = [URLQueryItem(name: "$select", value: "id"), URLQueryItem(name: "$top", value: "101"), URLQueryItem(name: "$filter", value: "receivedDateTime ge \(start) and receivedDateTime lt \(end)")]
        var next = components.url!
        var visited = Set<String>()
        var items = [[String: Any]]()
        while true {
            guard visited.count < 101, visited.insert(next.absoluteString).inserted,
                  let parts = URLComponents(url: next, resolvingAgainstBaseURL: false),
                  parts.scheme == "https", parts.host == "graph.microsoft.com", parts.port == nil,
                  parts.user == nil, parts.password == nil, parts.fragment == nil,
                  parts.percentEncodedPath == "/v1.0/me/messages" else { throw msError("Invalid Microsoft continuation") }
            var request = URLRequest(url: next)
            request.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
            let data = try send(request, 1_048_576)
            guard let object = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let page = object["value"] as? [[String: Any]], page.count <= 100 - items.count else {
                throw msError("Microsoft result is invalid or exceeds 100 messages")
            }
            items.append(contentsOf: page)
            guard let continuation = object["@odata.nextLink"] else { break }
            guard let link = continuation as? String, let url = URL(string: link) else { throw msError("Invalid Microsoft continuation") }
            next = url
        }
        var messages = [Data](); var total = 0
        for item in items {
            guard let id = item["id"] as? String, !id.isEmpty, id != ".", id != "..",
                  let escaped = id.addingPercentEncoding(withAllowedCharacters: CharacterSet.alphanumerics.union(CharacterSet(charactersIn: "-._~"))) else { throw msError("Invalid Microsoft message ID") }
            var messageRequest = URLRequest(url: URL(string: msBase + "/me/messages/" + escaped + "/$value")!)
            messageRequest.setValue("Bearer " + token, forHTTPHeaderField: "Authorization")
            let message = try send(messageRequest, msLimit - total)
            guard message.count <= msLimit - total else { throw msError("Microsoft batch exceeds 128 MiB") }
            total += message.count; messages.append(message)
        }
        let folder = URL(fileURLWithPath: directory, isDirectory: true)
        var written = [URL]()
        do {
            for (index, message) in messages.enumerated() {
                let file = folder.appendingPathComponent("\(index).eml")
                guard !FileManager.default.fileExists(atPath: file.path) else { throw msError("Microsoft output already exists") }
                try message.write(to: file, options: .withoutOverwriting)
                written.append(file)
            }
        } catch { for file in written { try? FileManager.default.removeItem(at: file) }; throw error }
        return messages.count
    }
}
func microsoftRead(email: String, since: Int, until: Int, directory: String) throws -> Int {
    let token = try msToken(email: email)
    return try MicrosoftReader(send: msSend).read(token: token, since: since, until: until, directory: directory)
}

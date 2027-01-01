import Foundation
import AppKit
import CryptoKit
import Security
import Darwin

private let gmailScope = "https://www.googleapis.com/auth/gmail.readonly"
private let tokenEndpoint = URL(string: "https://oauth2.googleapis.com/token")!
private let profileEndpoint = URL(string: "https://gmail.googleapis.com/gmail/v1/users/me/profile?fields=emailAddress")!
private let keychainService = "com.mailcrawl.google-oauth"

struct GoogleAuthError: LocalizedError {
    let message: String
    var errorDescription: String? { message }
}
private func problem(_ message: String) -> GoogleAuthError { GoogleAuthError(message: message) }

struct GoogleClient: Codable {
    let clientID: String
    let clientSecret: String
    enum CodingKeys: String, CodingKey { case clientID = "client_id", clientSecret = "client_secret" }
}
private struct ClientDocument: Decodable { let installed: GoogleClient }
private struct StoredGrant: Codable {
    let client: GoogleClient
    let refreshToken: String
    let accessToken: String?
    let expires: Date?
    init(client: GoogleClient, refreshToken: String, verified: GoogleTokenResponse) {
        self.client = client
        self.refreshToken = refreshToken
        self.accessToken = verified.accessToken
        self.expires = Date().addingTimeInterval(googleReuseWindow(verified.expiresIn))
    }
}
func googleReuseWindow(_ lifetime: Int?) -> TimeInterval {
    guard let lifetime, lifetime > 90 else { return 0 }
    return TimeInterval(min(300, lifetime - 90))
}
struct GoogleTokenResponse: Decodable {
    let accessToken: String
    let refreshToken: String?
    let scope: String?
    let tokenType: String
    let expiresIn: Int?
    enum CodingKeys: String, CodingKey {
        case accessToken = "access_token", refreshToken = "refresh_token", scope, tokenType = "token_type", expiresIn = "expires_in"
    }
}
private struct Profile: Decodable { let emailAddress: String }

func googleParseClient(_ data: Data) throws -> GoogleClient {
    let document = try JSONDecoder().decode(ClientDocument.self, from: data)
    guard !document.installed.clientID.isEmpty, !document.installed.clientSecret.isEmpty else { throw problem("Invalid installed Google OAuth client") }
    return document.installed
}
func googleValidateToken(_ token: GoogleTokenResponse) throws {
    guard !token.accessToken.isEmpty, token.tokenType.lowercased() == "bearer", let scope = token.scope,
          Set(scope.split(whereSeparator: { $0.isWhitespace }).map(String.init)) == Set([gmailScope]) else {
        throw problem("Google returned an unexpected access token or scope")
    }
}
func googleValidateProfile(_ data: Data, email: String) throws {
    let profile = try JSONDecoder().decode(Profile.self, from: data)
    guard !email.isEmpty, profile.emailAddress.caseInsensitiveCompare(email) == .orderedSame else { throw problem("Google mailbox does not match the requested account") }
}
func googleParseCallback(_ target: String, state: String) throws -> String {
    guard let parts = URLComponents(string: "http://127.0.0.1" + target), parts.path == "/oauth2callback", parts.fragment == nil else { throw problem("Invalid OAuth callback") }
    let items = parts.queryItems ?? []
    func single(_ name: String) -> String? {
        let values = items.filter { $0.name == name }
        return values.count == 1 ? values[0].value : nil
    }
    guard single("state") == state else { throw problem("OAuth state mismatch") }
    guard items.filter({ $0.name == "error" }).isEmpty, let code = single("code"), !code.isEmpty else { throw problem("Google authorization was denied or incomplete") }
    return code
}
func randomURLSafe(_ count: Int) throws -> String {
    var bytes = [UInt8](repeating: 0, count: count)
    guard SecRandomCopyBytes(kSecRandomDefault, bytes.count, &bytes) == errSecSuccess else { throw problem("Secure randomness unavailable") }
    return Data(bytes).base64EncodedString().replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
}
func challenge(_ verifier: String) -> String {
    Data(SHA256.hash(data: Data(verifier.utf8))).base64EncodedString().replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "")
}
func form(_ fields: [(String, String)]) -> Data {
    let allowed = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
    return Data(fields.map { "\($0.0.addingPercentEncoding(withAllowedCharacters: allowed)!)=\($0.1.addingPercentEncoding(withAllowedCharacters: allowed)!)" }.joined(separator: "&").utf8)
}
private final class NoRedirect: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
}
private func request(_ request: URLRequest) throws -> Data {
    let semaphore = DispatchSemaphore(value: 0)
    let lock = NSLock()
    var result: Result<Data, Error> = .failure(problem("Google request timed out"))
    let config = URLSessionConfiguration.ephemeral
    config.timeoutIntervalForRequest = 30
    config.timeoutIntervalForResource = 35
    config.urlCache = nil
    config.httpCookieStorage = nil
    let delegate = NoRedirect()
    let session = URLSession(configuration: config, delegate: delegate, delegateQueue: nil)
    let task = session.dataTask(with: request) { data, response, error in
        lock.lock(); defer { lock.unlock(); semaphore.signal() }
        if error != nil { result = .failure(problem("Google request failed")); return }
        guard let http = response as? HTTPURLResponse, (200...299).contains(http.statusCode), let data = data, data.count <= 1_048_576 else { result = .failure(problem("Google request was rejected")); return }
        result = .success(data)
    }
    task.resume()
    if semaphore.wait(timeout: .now() + 40) == .timedOut { task.cancel(); session.invalidateAndCancel(); throw problem("Google request timed out") }
    session.finishTasksAndInvalidate()
    lock.lock(); defer { lock.unlock() }
    return try result.get()
}
private func exchange(_ fields: [(String, String)]) throws -> GoogleTokenResponse {
    var req = URLRequest(url: tokenEndpoint)
    req.httpMethod = "POST"
    req.setValue("application/x-www-form-urlencoded", forHTTPHeaderField: "Content-Type")
    req.httpBody = form(fields)
    let token = try JSONDecoder().decode(GoogleTokenResponse.self, from: request(req))
    try googleValidateToken(token)
    return token
}
private func verifyMailbox(_ token: String, email: String) throws {
    var req = URLRequest(url: profileEndpoint)
    req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
    try googleValidateProfile(request(req), email: email)
}
private func keychainQuery(_ email: String) -> [String: Any] {
    [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: keychainService, kSecAttrAccount as String: email.lowercased()]
}
private func save(_ grant: StoredGrant, email: String) throws {
    let data = try JSONEncoder().encode(grant)
    let query = keychainQuery(email)
    let status = SecItemUpdate(query as CFDictionary, [kSecValueData as String: data, kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly] as CFDictionary)
    if status == errSecItemNotFound {
        var item = query
        item[kSecValueData as String] = data
        item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        guard SecItemAdd(item as CFDictionary, nil) == errSecSuccess else { throw problem("Could not save Google credentials in Keychain") }
    } else if status != errSecSuccess { throw problem("Could not update Google credentials in Keychain") }
}
private func load(email: String) throws -> StoredGrant {
    var query = keychainQuery(email)
    query[kSecReturnData as String] = true
    query[kSecMatchLimit as String] = kSecMatchLimitOne
    var value: CFTypeRef?
    guard SecItemCopyMatching(query as CFDictionary, &value) == errSecSuccess, let data = value as? Data else { throw problem("No Google credentials for this account; sign in first") }
    return try JSONDecoder().decode(StoredGrant.self, from: data)
}
func listener() throws -> (Int32, UInt16) {
    let fd = socket(AF_INET, SOCK_STREAM, 0)
    guard fd >= 0 else { throw problem("Cannot create OAuth loopback listener") }
    var address = sockaddr_in()
    address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
    address.sin_family = sa_family_t(AF_INET)
    address.sin_port = 0
    address.sin_addr = in_addr(s_addr: in_addr_t(INADDR_LOOPBACK).bigEndian)
    let bound = withUnsafePointer(to: &address) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) } }
    guard bound == 0, listen(fd, 8) == 0 else { close(fd); throw problem("Cannot bind OAuth loopback listener") }
    var size = socklen_t(MemoryLayout<sockaddr_in>.size)
    let named = withUnsafeMutablePointer(to: &address) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &size) } }
    guard named == 0 else { close(fd); throw problem("Cannot inspect OAuth listener") }
    return (fd, UInt16(bigEndian: address.sin_port))
}
func receiveCode(_ fd: Int32, state: String) throws -> String {
    let deadline = Date().addingTimeInterval(180)
    while Date() < deadline {
        var descriptor = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
        let remaining = max(1, Int(deadline.timeIntervalSinceNow * 1000))
        let ready = poll(&descriptor, 1, Int32(min(remaining, 1000)))
        if ready < 0 { if errno == EINTR { continue }; throw problem("OAuth listener failed") }
        if ready == 0 { continue }
        let client = accept(fd, nil, nil)
        if client < 0 { continue }
        var noSigPipe: Int32 = 1
        _ = setsockopt(client, SOL_SOCKET, SO_NOSIGPIPE, &noSigPipe, socklen_t(MemoryLayout<Int32>.size))
        var timeout = timeval(tv_sec: 2, tv_usec: 0)
        _ = setsockopt(client, SOL_SOCKET, SO_RCVTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size))
        var buffer = [UInt8](repeating: 0, count: 8192)
        let count = recv(client, &buffer, buffer.count, 0)
        let text = count > 0 ? String(bytes: buffer.prefix(count), encoding: .utf8) : nil
        let first = text?.components(separatedBy: "\r\n").first?.split(separator: " ") ?? []
        let code = first.count == 3 && first[0] == "GET" ? try? googleParseCallback(String(first[1]), state: state) : nil
        let body = code == nil ? "Invalid authorization response." : "Authorization received. You may close this window."
        let response = "HTTP/1.1 \(code == nil ? "400 Bad Request" : "200 OK")\r\nContent-Type: text/plain; charset=utf-8\r\nCache-Control: no-store\r\nContent-Length: \(body.utf8.count)\r\nConnection: close\r\n\r\n\(body)"
        _ = response.withCString { send(client, $0, strlen($0), 0) }
        close(client)
        if let code = code { return code }
    }
    throw problem("Google sign-in timed out")
}
func googleLogin(email: String, clientFile: String, persist: Bool = true) throws {
    guard !email.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { throw problem("An account email is required") }
    let client = try googleParseClient(Data(contentsOf: URL(fileURLWithPath: clientFile)))
    let verifier = try randomURLSafe(32)
    let state = try randomURLSafe(32)
    let (fd, port) = try listener()
    defer { close(fd) }
    let redirect = "http://127.0.0.1:\(port)/oauth2callback"
    var url = URLComponents(string: "https://accounts.google.com/o/oauth2/v2/auth")!
    url.queryItems = [URLQueryItem(name: "client_id", value: client.clientID), URLQueryItem(name: "redirect_uri", value: redirect), URLQueryItem(name: "response_type", value: "code"), URLQueryItem(name: "scope", value: gmailScope), URLQueryItem(name: "access_type", value: persist ? "offline" : "online"), URLQueryItem(name: "prompt", value: "consent"), URLQueryItem(name: "login_hint", value: email), URLQueryItem(name: "state", value: state), URLQueryItem(name: "code_challenge", value: challenge(verifier)), URLQueryItem(name: "code_challenge_method", value: "S256")]
    guard let browserURL = url.url, NSWorkspace.shared.open(browserURL) else { throw problem("Could not open browser for Google sign-in") }
    let code = try receiveCode(fd, state: state)
    let token = try exchange([("code", code), ("client_id", client.clientID), ("client_secret", client.clientSecret), ("redirect_uri", redirect), ("grant_type", "authorization_code"), ("code_verifier", verifier)])
    try verifyMailbox(token.accessToken, email: email)
    guard persist else { return }
    guard let refresh = token.refreshToken, !refresh.isEmpty else { throw problem("Google did not provide a refresh token") }
    try save(StoredGrant(client: client, refreshToken: refresh, verified: token), email: email)
}
func googleToken(email: String) throws -> String {
    let grant = try load(email: email)
    if let expires = grant.expires, expires > Date(), expires.timeIntervalSinceNow <= 300,
       let cached = grant.accessToken, !cached.isEmpty { return cached }
    let token = try exchange([("client_id", grant.client.clientID), ("client_secret", grant.client.clientSecret), ("refresh_token", grant.refreshToken), ("grant_type", "refresh_token"), ("scope", gmailScope)])
    try verifyMailbox(token.accessToken, email: email)
    let refresh = token.refreshToken.flatMap { $0.isEmpty ? nil : $0 } ?? grant.refreshToken
    try save(StoredGrant(client: grant.client, refreshToken: refresh, verified: token), email: email)
    return token.accessToken
}

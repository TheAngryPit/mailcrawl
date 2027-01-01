import Foundation

@main struct MicrosoftTests {
    static func main() throws {
        func reject(_ action: () throws -> Void) { do { try action(); fatalError("Expected rejection") } catch {} }
        let client = try microsoftParseClient(Data(#"{"client_id":"00000000-0000-4000-8000-000000000001"}"#.utf8))
        precondition(client.clientID == "00000000-0000-4000-8000-000000000001")
        reject { _ = try microsoftParseClient(Data(#"{"client_id":""}"#.utf8)) }
        reject { _ = try microsoftParseClient(Data(#"{"client_id":"invalid"}"#.utf8)) }
        reject { _ = try microsoftParseClient(Data(#"{"client_id":"00000000-0000-0000-0000-000000000000"}"#.utf8)) }
        let publicID = "00000000-0000-4000-8000-000000000001"
        let publicClient = try microsoftClient(source: "public:" + publicID)
        precondition(publicClient.clientID == publicID)
        for invalid in ["", "invalid", "00000000-0000-0000-0000-000000000000", publicID + "x", " " + publicID, publicID.replacingOccurrences(of: "-", with: "")] {
            reject { _ = try microsoftClient(source: "public:" + invalid) }
        }
        let verify = try microsoftAuthURL(client: client, email: "owner@example.com", port: 43210, verifier: "test-verifier", state: "test-state", persist: false)
        let sync = try microsoftAuthURL(client: client, email: "owner@example.com", port: 43210, verifier: "test-verifier", state: "test-state", persist: true)
        let fields = URLComponents(url: verify.url, resolvingAgainstBaseURL: false)!.queryItems!
        func value(_ key: String) -> String? { fields.first { $0.name == key }?.value }
        precondition(verify.redirect == "http://localhost:43210/oauth2callback")
        precondition(value("redirect_uri") == verify.redirect && value("code_challenge_method") == "S256")
        precondition(value("code_challenge") == challenge("test-verifier") && value("state") == "test-state")
        precondition(value("scope") == "Mail.Read User.Read" && sync.scopes == "Mail.Read User.Read offline_access")
        reject { _ = try microsoftAuthURL(client: client, email: "owner@example.com", port: 0, verifier: "test", state: "state", persist: false) }
        func token(_ scope: String) throws -> MicrosoftToken {
            try JSONDecoder().decode(MicrosoftToken.self, from: Data("{\"access_token\":\"fixture\",\"token_type\":\"Bearer\",\"scope\":\"\(scope)\"}".utf8))
        }
        try microsoftValidateToken(token("Mail.Read User.Read"))
        reject { try microsoftValidateToken(token("Mail.Read User.Read Mail.ReadWrite")) }
        reject { try microsoftValidateToken(token("Mail.Read")) }
        try microsoftValidateProfile(Data(#"{"mail":"OWNER@example.com"}"#.utf8), email: "owner@example.com")
        reject { try microsoftValidateProfile(Data(#"{"mail":"other@example.com"}"#.utf8), email: "owner@example.com") }
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: dir) }
        let config = dir.appendingPathComponent("client.json")
        try Data(#"{"client_id":"00000000-0000-4000-8000-000000000001"}"#.utf8).write(to: config)
        let fileClient = try microsoftClient(source: config.path)
        precondition(fileClient.clientID == publicID)
        reject { _ = try microsoftClient(source: dir.appendingPathComponent("missing.json").path) }
        var calls = 0
        let reader = MicrosoftReader { request, _ in
            calls += 1
            precondition(request.url?.host == "graph.microsoft.com")
            precondition(request.value(forHTTPHeaderField: "Authorization") == "Bearer fixture")
            if calls == 1 {
                let components = URLComponents(url: request.url!, resolvingAgainstBaseURL: false)!
                let filter = components.queryItems!.first { $0.name == "$filter" }!.value!
                precondition(filter.contains(" ge ") && filter.contains(" lt "))
                return Data(#"{"value":[{"id":"id/one"},{"id":"two"}]}"#.utf8)
            }
            return Data("synthetic MIME \(calls)".utf8)
        }
        let count = try reader.read(token: "fixture", since: 1, until: 2, directory: dir.path)
        precondition(count == 2 && calls == 3)
        let first = try Data(contentsOf: dir.appendingPathComponent("0.eml"))
        precondition(first == Data("synthetic MIME 2".utf8))
        reject { _ = try reader.read(token: "fixture", since: 2, until: 2, directory: dir.path) }
        let page = MicrosoftReader { _, _ in Data(#"{"value":[],"@odata.nextLink":"https://evil.example.com"}"#.utf8) }
        reject { _ = try page.read(token: "fixture", since: 1, until: 2, directory: dir.path) }
        var pageCalls = 0
        let pages = MicrosoftReader { request, _ in
            pageCalls += 1
            switch pageCalls {
            case 1: return Data(#"{"value":[{"id":"one"}],"@odata.nextLink":"https://graph.microsoft.com/v1.0/me/messages?$skiptoken=fixture"}"#.utf8)
            case 2:
                precondition(request.url?.query?.contains("$skiptoken=fixture") == true)
                return Data(#"{"value":[{"id":"two"}]}"#.utf8)
            default: return Data("synthetic".utf8)
            }
        }
        let pageDir = dir.appendingPathComponent("pages")
        try FileManager.default.createDirectory(at: pageDir, withIntermediateDirectories: false)
        let pageCount = try pages.read(token: "fixture", since: 1, until: 2, directory: pageDir.path)
        precondition(pageCount == 2)
        precondition(pageCalls == 4)
        let cycle = MicrosoftReader { _, _ in Data(#"{"value":[],"@odata.nextLink":"https://graph.microsoft.com/v1.0/me/messages?$skiptoken=cycle"}"#.utf8) }
        reject { _ = try cycle.read(token: "fixture", since: 1, until: 2, directory: dir.path) }
        let many = MicrosoftReader { _, _ in try JSONSerialization.data(withJSONObject: ["value": Array(repeating: ["id":"x"], count: 101)]) }
        reject { _ = try many.read(token: "fixture", since: 1, until: 2, directory: dir.path) }
        print("PASS Microsoft synthetic identity, scopes, dates, MIME and overflow guards")
    }
}

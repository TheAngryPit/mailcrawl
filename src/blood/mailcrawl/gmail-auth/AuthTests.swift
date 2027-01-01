import Foundation

@main struct AuthTests {
    static func main() throws {
        func reject(_ action: () throws -> Void) {
            do { try action(); fatalError("Expected rejection") } catch { }
        }
        let client = try googleParseClient(Data(#"{"installed":{"client_id":"synthetic-client","client_secret":"synthetic-secret"}}"#.utf8))
        precondition(client.clientID == "synthetic-client")
        reject { _ = try googleParseClient(Data(#"{"web":{"client_id":"x","client_secret":"y"}}"#.utf8)) }
        reject { _ = try googleParseClient(Data(#"{"installed":{"client_id":"","client_secret":"x"}}"#.utf8)) }
        precondition(googleReuseWindow(nil) == 0 && googleReuseWindow(60) == 0)
        precondition(googleReuseWindow(120) == 30 && googleReuseWindow(3600) == 300)
        let decoder = JSONDecoder()
        func token(_ scope: String) throws -> GoogleTokenResponse {
            try decoder.decode(GoogleTokenResponse.self, from: Data("{\"access_token\":\"synthetic\",\"token_type\":\"Bearer\",\"scope\":\"\(scope)\"}".utf8))
        }
        let readonly = "https://www.googleapis.com/auth/gmail.readonly"
        try googleValidateToken(token(readonly))
        reject { try googleValidateToken(token(readonly + " https://www.googleapis.com/auth/gmail.modify")) }
        reject { try googleValidateToken(token("https://www.googleapis.com/auth/gmail.modify")) }
        let noScope = try decoder.decode(GoogleTokenResponse.self, from: Data(#"{"access_token":"synthetic","token_type":"Bearer"}"#.utf8))
        reject { try googleValidateToken(noScope) }
        try googleValidateProfile(Data(#"{"emailAddress":"OWNER@example.com"}"#.utf8), email: "owner@example.com")
        reject { try googleValidateProfile(Data(#"{"emailAddress":"other@example.com"}"#.utf8), email: "owner@example.com") }
        let code = try googleParseCallback("/oauth2callback?state=state1&code=code1", state: "state1")
        precondition(code == "code1")
        reject { _ = try googleParseCallback("/oauth2callback?state=wrong&code=code1", state: "state1") }
        reject { _ = try googleParseCallback("/oauth2callback?state=state1&state=state1&code=code1", state: "state1") }
        reject { _ = try googleParseCallback("/oauth2callback?state=state1&code=one&code=two", state: "state1") }
        reject { _ = try googleParseCallback("/other?state=state1&code=code1", state: "state1") }
        reject { _ = try googleParseCallback("/oauth2callback?state=state1&error=access_denied", state: "state1") }
        print("Synthetic Google OAuth validation tests passed")
    }
}

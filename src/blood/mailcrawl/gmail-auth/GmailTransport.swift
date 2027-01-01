import Foundation
import Security

typealias JSONObject = [String: Any]
enum GmailFailure: Error { case invalid }

private final class LimitedReply: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    private var data = Data()
    private let limit = 64 * 1024 * 1024
    private let done = DispatchSemaphore(value: 0)
    private var accepted = false

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive chunk: Data) {
        guard chunk.count <= limit - data.count else { dataTask.cancel(); return }
        data.append(chunk)
    }
    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        accepted = error == nil && (task.response as? HTTPURLResponse)?.statusCode == 200
        done.signal()
    }
    func send(_ request: URLRequest) throws -> JSONObject {
        let config = URLSessionConfiguration.ephemeral
        config.urlCache = nil
        config.httpCookieStorage = nil
        config.timeoutIntervalForResource = 35
        let session = URLSession(configuration: config, delegate: self, delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        session.dataTask(with: request).resume()
        guard done.wait(timeout: .now()+38) == .success, accepted,
              let value = try JSONSerialization.jsonObject(with: data) as? JSONObject else { throw GmailFailure.invalid }
        return value
    }
}

func composioKey(_ id: String) throws -> String {
    let query: JSONObject = [kSecClass as String:kSecClassGenericPassword,
        kSecAttrService as String:"com.mailcrawl.composio", kSecAttrAccount as String:id, kSecReturnData as String:true]
    var value: CFTypeRef?
    guard SecItemCopyMatching(query as CFDictionary, &value) == errSecSuccess, let bytes = value as? Data,
          let key = String(data:bytes, encoding:.utf8), !key.isEmpty, !key.contains(where: \.isWhitespace) else { throw GmailFailure.invalid }
    return key
}

struct GmailTransport {
    let send: (URLRequest) throws -> JSONObject
    init(send: @escaping (URLRequest) throws -> JSONObject = { try LimitedReply().send($0) }) { self.send = send }

    func read(provider: String, email: String, account: String, tool: String, input: JSONObject,
              google: (String) throws -> String = googleToken, composio: (String) throws -> String = composioKey) throws -> Data {
        guard ["search_threads","get_thread","get_message","list_labels"].contains(tool) else { throw GmailFailure.invalid }
        let endpoint = "https://gmailmcp.googleapis.com/mcp/v1"
        let rpc: JSONObject = ["jsonrpc":"2.0","id":1,"method":"tools/call","params":["name":tool,"arguments":input]]
        let reply: JSONObject
        switch provider {
        case "google" where account.isEmpty:
            var req = URLRequest(url:URL(string:endpoint)!)
            req.httpMethod = "POST"
            req.setValue("application/json",forHTTPHeaderField:"Content-Type")
            req.setValue("application/json, text/event-stream",forHTTPHeaderField:"Accept")
            req.setValue("Bearer " + (try google(email)),forHTTPHeaderField:"Authorization")
            req.httpBody = try JSONSerialization.data(withJSONObject:rpc)
            reply = try send(req)
        case "composio" where account.range(of:"^ca_[A-Za-z0-9_-]{1,125}$",options:.regularExpression) != nil:
            let key = try composio(account)
            func proxy(_ endpoint: String, _ body: JSONObject?) throws -> JSONObject {
                var req = URLRequest(url:URL(string:"https://backend.composio.dev/api/v3.1/tools/execute/proxy")!)
                req.httpMethod = "POST"
                req.setValue("application/json",forHTTPHeaderField:"Content-Type")
                req.setValue(key,forHTTPHeaderField:"x-api-key")
                var payload: JSONObject = ["connected_account_id":account,"endpoint":endpoint,"method":body == nil ? "GET":"POST"]
                if let body {
                    payload["body"] = body
                    payload["parameters"] = [
                        ["name":"Accept","type":"header","value":"application/json, text/event-stream"],
                        ["name":"Content-Type","type":"header","value":"application/json"]
                    ]
                }
                req.httpBody = try JSONSerialization.data(withJSONObject:payload)
                let response = try send(req)
                guard response["status"] as? Int == 200, let value = response["data"] as? JSONObject else { throw GmailFailure.invalid }
                return value
            }
            let profile = try proxy("https://gmail.googleapis.com/gmail/v1/users/me/profile",nil)
            guard (profile["emailAddress"] as? String)?.lowercased()==email.lowercased() else { throw GmailFailure.invalid }
            reply = try proxy(endpoint,rpc)
        default: throw GmailFailure.invalid
        }
        guard reply["jsonrpc"] as? String == "2.0", reply["id"] as? Int == 1, reply["error"] == nil,
              let result = reply["result"] as? JSONObject else { throw GmailFailure.invalid }
        return try JSONSerialization.data(withJSONObject: result)
    }
}

import Foundation

@main struct TransportTests {
    static func main() throws {
        for provider in ["google","composio"] {
            var calls = 0
            let direct = provider == "google"
            let transport = GmailTransport { request in
                calls += 1
                let payload = try JSONSerialization.jsonObject(with: request.httpBody!) as! JSONObject
                let rpc: JSONObject
                if direct {
                    precondition(request.url?.host == "gmailmcp.googleapis.com")
                    precondition(request.value(forHTTPHeaderField:"Authorization") == "Bearer fixture")
                    rpc = payload
                } else {
                    precondition(request.url?.host == "backend.composio.dev" && request.value(forHTTPHeaderField:"Authorization") == nil)
                    precondition(payload["connected_account_id"] as? String == "ca_fixture")
                    if payload["method"] as? String == "GET" {
                        return ["status":200,"data":["emailAddress":"owner@example.com"]]
                    }
                    precondition(payload["endpoint"] as? String == "https://gmailmcp.googleapis.com/mcp/v1")
                    let headers = payload["parameters"] as! [[String:String]]
                    precondition(headers.contains(["name":"Accept","type":"header","value":"application/json, text/event-stream"]))
                    precondition(headers.contains(["name":"Content-Type","type":"header","value":"application/json"]))
                    rpc = payload["body"] as! JSONObject
                }
                precondition(rpc["method"] as? String == "tools/call")
                let response: JSONObject = ["jsonrpc":"2.0","id":1,"result":["structuredContent":["threads":[]]]]
                if direct { return response }
                return ["status":200,"data":response]
            }
            func read(_ tool: String, _ email: String = "owner@example.com") throws {
                _ = try transport.read(provider:provider,email:email,account:direct ? "" : "ca_fixture",tool:tool,input:[:],
                    google:{_ in precondition(direct);return "fixture"},composio:{_ in precondition(!direct);return "fixture"})
            }
            try read("search_threads")
            do { try read("send_message"); fatalError() } catch {}
            precondition(calls == (direct ? 1:2))
            if !direct {
                do { try read("get_thread","other@example.com"); fatalError() } catch {}
                precondition(calls == 3)
            }
        }
        print("PASS direct MCP, pinned Composio, wrong identity, write rejection")
    }
}

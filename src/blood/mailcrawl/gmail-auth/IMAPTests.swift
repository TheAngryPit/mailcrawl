import Foundation

@main struct IMAPTests {
    static func main() throws {
        func reject(_ action: () throws -> Void) {
            do { try action(); fatalError("Expected rejection") } catch { }
        }
        let binding = try imapParseBinding(Data(#"{"host":"MAIL.Example.COM","folder":"INBOX"}"#.utf8), email: "owner@example.com")
        precondition(binding == IMAPBinding(host: "mail.example.com", folder: "INBOX", username: "owner@example.com"))
        for host in ["imap.gmail.com", "imap.googlemail.com", "imap.google.com", "imap.googleapis.com", "host..example.com", "example.com:993"] {
            let data = try JSONSerialization.data(withJSONObject: ["host": host, "folder": "INBOX"])
            reject { _ = try imapParseBinding(data, email: "owner@example.com") }
        }
        reject { _ = try imapParseBinding(Data(#"{"host":"mail.example.com","folder":"INBOX\r\nBAD"}"#.utf8), email: "owner@example.com") }
        let uids = try imapSearchUIDs(["* SEARCH 1 4 200"])
        precondition(uids == [1, 4, 200])
        let empty = try imapSearchUIDs(["* SEARCH"])
        precondition(empty.isEmpty)
        reject { _ = try imapSearchUIDs(["* SEARCH 1 1"]) }
        reject { _ = try imapSearchUIDs(["* SEARCH 0"]) }
        let many = try imapSearchUIDs(["* SEARCH " + (1...101).map(String.init).joined(separator: " ")])
        precondition(many.count == 101)
        reject { _ = try imapSearchUIDs(["* SEARCH " + (1...10001).map(String.init).joined(separator: " ")]) }
        let (date, size) = try imapMetadata(["* 1 FETCH (UID 42 INTERNALDATE \"01-Jan-2027 00:00:00 +0000\" RFC822.SIZE 12)"], uid: 42)
        precondition(date.timeIntervalSince1970 == 1798761600 && size == 12)
        let east = try imapMetadata(["* 1 FETCH (UID 42 INTERNALDATE \"02-Jan-2027 01:00:00 +0900\" RFC822.SIZE 12)"], uid: 42)
        precondition(east.0.timeIntervalSince1970 == 1798761600 + 16 * 3600)
        let dates = try imapSearchDates(since: 1798761600, until: 1798761600 + 18 * 3600)
        precondition(dates == "SINCE 31-Dec-2026 BEFORE 3-Jan-2027")
        let reordered = try imapMetadata(["* 1 FETCH (RFC822.SIZE 12 UID 42 INTERNALDATE \"01-Jan-2027 00:00:00 +0000\")"], uid: 42)
        precondition(reordered.0 == date && reordered.1 == size)
        reject { _ = try imapMetadata(["* 1 FETCH (UID 42 INTERNALDATE \"01-Jan-2027 00:00:00 +0000\" RFC822.SIZE 12)"], uid: 43) }
        reject { _ = try imapMetadata(["* 1 FETCH (UID 42 INTERNALDATE \"01-Jan-2027 00:00:00 +0000\" RFC822.SIZE 134217729)"], uid: 42) }
        let epoch = 1798761600
        let greeting = "* OK fixture\r\n"
        let search = "* SEARCH 42\r\nM1 OK search\r\n"
        let meta = "* 1 FETCH (RFC822.SIZE 4 UID 42 INTERNALDATE \"01-Jan-2027 00:00:00 +0000\")\r\nM2 OK metadata\r\n"
        let fetch = "* 1 FETCH (UID 42 BODY[] {4}\r\ntest)\r\nM3 OK fetch\r\n"
        let session = try IMAPConnection(script: Data((greeting + search + meta + fetch).utf8))
        let bodies = try imapCollect(connection: session, since: epoch, until: epoch + 1)
        precondition(bodies == [Data("test".utf8)])
        precondition(session.sentCommands.count == 3 && session.sentCommands[0].hasPrefix("UID SEARCH ") && session.sentCommands[1].hasPrefix("UID FETCH ") && session.sentCommands[2] == "UID FETCH 42 (UID BODY.PEEK[])")
        for malformed in ["* 1 FETCH (UID 42 BODY[] {5}\r\ntest!x", "* 1 FETCH (UID 42 BODY[] {4}\r\nte"] {
            let bad = try IMAPConnection(script: Data((greeting + search + meta + malformed).utf8))
            reject { _ = try imapCollect(connection: bad, since: epoch, until: epoch + 1) }
        }
        let numbers = (1...101).map(String.init).joined(separator: " ")
        let first = (1...100).map { "* \($0) FETCH (UID \($0) RFC822.SIZE 4 INTERNALDATE \"31-Dec-2026 00:00:00 +0000\")\r\n" }.joined()
        let second = "* 101 FETCH (UID 101 RFC822.SIZE 4 INTERNALDATE \"01-Jan-2027 00:00:00 +0000\")\r\n"
        let manyTranscript = greeting + "* SEARCH \(numbers)\r\nM1 OK search\r\n" + first + "M2 OK first\r\n" + second + "M3 OK second\r\n" + "* 101 FETCH (UID 101 BODY[] {4}\r\ntest)\r\nM4 OK fetch\r\n"
        let manySession = try IMAPConnection(script: Data(manyTranscript.utf8))
        let one = try imapCollect(connection: manySession, since: epoch, until: epoch + 1)
        precondition(one == [Data("test".utf8)] && manySession.sentCommands.count == 4)
        let matchingFirst = first.replacingOccurrences(of: "31-Dec-2026", with: "01-Jan-2027")
        let tooManyTranscript = greeting + "* SEARCH \(numbers)\r\nM1 OK search\r\n" + matchingFirst + "M2 OK first\r\n" + second + "M3 OK second\r\n"
        let tooMany = try IMAPConnection(script: Data(tooManyTranscript.utf8))
        reject { _ = try imapCollect(connection: tooMany, since: epoch, until: epoch + 1) }
        precondition(tooMany.sentCommands.count == 3)
        let exclusive = try IMAPConnection(script: Data((greeting + search + meta).utf8))
        let none = try imapCollect(connection: exclusive, since: epoch - 1, until: epoch)
        precondition(none.isEmpty && exclusive.sentCommands.count == 2)
        print("Synthetic IMAP validation tests passed")
    }
}

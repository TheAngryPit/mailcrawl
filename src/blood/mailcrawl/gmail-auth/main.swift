import Foundation
let args = Array(CommandLine.arguments.dropFirst())
do {
    if args.count == 4, args[0] == "verify" {
        switch args[1] {
        case "google": try googleLogin(email: args[2], clientFile: args[3], persist: false)
        case "microsoft": try microsoftLogin(email: args[2], clientFile: args[3], persist: false)
        case "imap": try imapLogin(email: args[2], clientFile: args[3], persist: false)
        default: throw GmailFailure.invalid
        }
        print("Verified. No local grant saved.")
    } else if args.count == 4, args[0] == "connect" {
        switch args[1] {
        case "microsoft": try microsoftLogin(email: args[2], clientFile: args[3])
        case "imap": try imapLogin(email: args[2], clientFile: args[3])
        default: throw GmailFailure.invalid
        }
    } else if args.count == 6, args[0] == "sync", let start = Int(args[3]), let end = Int(args[4]), start > 0, end > start {
        let count: Int
        switch args[1] {
        case "microsoft": count = try microsoftRead(email: args[2], since: start, until: end, directory: args[5])
        case "imap": count = try imapRead(email: args[2], since: start, until: end, directory: args[5])
        default: throw GmailFailure.invalid
        }
        print(count)
    } else if args.count == 3, args[0] == "login" {
        try googleLogin(email:args[1],clientFile:args[2])
    } else if args.count == 6, args[0] == "read",
              let input = try JSONSerialization.jsonObject(with:Data(args[5].utf8)) as? JSONObject {
        let data = try GmailTransport().read(provider:args[1],email:args[2],account:args[3],tool:args[4],input:input)
        FileHandle.standardOutput.write(data)
    } else { throw GmailFailure.invalid }
} catch {
    FileHandle.standardError.write(Data("Mailbox authorization or read failed.\n".utf8))
    exit(1)
}

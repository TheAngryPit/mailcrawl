// SPDX-License-Identifier: MIT
// Local test double. No provider dependency or network client.
import { appendFileSync, readFileSync } from "node:fs";
import { strict as assert } from "node:assert";

type Phase = "empty" | "bad-json" | "partial" | "crash" | "wrong-id" | "ok" | "mixed";
type Input = {
  messageId?: string;
  threadId?: string;
  messageFormat?: string;
  view?: string;
  query?: string;
};
const phase = readFileSync("phase", "utf8").trim() as Phase;
const [verb, path, flag, raw] = process.argv.slice(2);
const {accountId, input}: {accountId: string; input: Input} = JSON.parse(raw);
assert.equal(verb, "call");
assert.equal(flag, "--input");
assert.equal(accountId, "example-fixture");
const [root, namespace, method, extra] = path.split(".");
assert.equal(root, "tools");
assert.equal(namespace, "example_mail");
assert.equal(extra, undefined);
assert.ok(["search_threads", "get_thread", "list_labels", "get_message"].includes(method));
appendFileSync("calls", [phase,method,input.messageId ?? "",input.messageFormat ?? ""].join("|")+"\n");
const messages = ["a1", "a2"].map((id, n) => ({
  id, threadId: "be", labelIds: ["INBOX"], internalDate: String((250+n)*1000),
}));
function wrap(value: unknown) {
  console.log(JSON.stringify({execution: {ok:true, value:{ok:true, value}}}));
}
function send(structuredContent: object) {
  wrap({structuredContent});
}
switch (method) {
  case "search_threads": {
    assert.equal(input.view, "THREAD_VIEW_IDS_ONLY");
    send({threads: phase==="empty" ? [] : [{id: "be"}]});
    break;
  }
  case "get_thread": {
    assert.equal(input.threadId, "be");
    assert.equal(input.messageFormat, "METADATA_ONLY");
    send({id:"be", messageCount:2, messages});
    break;
  }
  case "list_labels": {
    send({labels:[{labelId:"INBOX",name:"Inbox",labelType:"SYSTEM"}]});
    break;
  }
  case "get_message": {
    const found = messages.find(m => m.id === input.messageId);
    assert.ok(found);
    if(input.messageFormat==="RAW") {
      if (phase==="mixed" && found.id==="a1") {
        const mime = [
          "From: Sender <sender@example.com>", "To: owner@example.com",
          "Subject: Orchard", "Message-ID: <pear@example.com>",
          'Content-Type: multipart/mixed; boundary=X', "",
          "--X", "Content-Type: text/plain", "", "Williams pear",
          "--X", "Content-Type: application/octet-stream",
          'Content-Disposition: attachment; filename="example.bin"',
          "Content-Transfer-Encoding: base64", "", "YWJjZA==", "--X--", ""
        ].join("\r\n");
        send({...found,raw:Buffer.from(mime).toString("base64url")});
        break;
      }
      wrap({isError:true,content:[{type:"text",text:"INVALID_ARGUMENT RAW not supported"}]});
      break;
    }
    assert.equal(input.messageFormat,"FULL_CONTENT");
    if(found.id==="a2") {
      if(phase==="crash") process.exit(72);
      if(phase==="bad-json") {console.log("{");break;}
      if(phase==="partial") {send({omittedContent:true});break;}
      if(phase==="wrong-id") {send({...found,id:"c9"});break;}
    }
    send({...found,subject:"Synthetic greenhouse",sender:"sender@example.com",plaintextBody:"A saffron crocus in the garden."});
    break;
  }
}

#!/usr/bin/env python3
"""Generate synthetic PSTs with ost2pst 0bc4ec0; output is never replaced."""
import argparse
import hashlib
import json
from pathlib import Path
import zlib

import ostpst.messaging as mail
from ostpst import ndb


class File(ndb.PSTFile):
    def _make_xblock(self, child_bids, level, total):
        if level == 1:
            children = set(child_bids)
            total = sum(len(b.payload) for b in self._blocks if b.bid in children)
        return super()._make_xblock(child_bids, level, total)

    def add_hn(self, blocks):
        if len(blocks) > 1 and blocks[0][2:4] != b"\xec\x7c":
            blocks = [block.ljust(8176, b"\xa5") for block in blocks[:-1]] + blocks[-1:]
        return super().add_hn(blocks)


class ExportProperties(mail.PropertyContext):
    """Model a terminated header and a present empty value with storage overhead."""
    def set_unicode(self, propid, text):
        super().set_unicode(propid, text + "\0" if propid == 0x007D else text)

    def set_binary(self, propid, data):
        if propid == mail.PID_ATTACH_DATA and not data:
            self._props[propid] = (0x0102, bytes(4), False)
        else:
            super().set_binary(propid, data)

    def set_long(self, propid, value):
        super().set_long(propid, 128 if propid == mail.PID_ATTACH_SIZE and value == 0 else value)


class Builder(mail.PstBuilder):
    def _emit_message(self, msg, parent_nid):
        pc = mail.PropertyContext()
        for key, value in ((mail.PID_MESSAGE_CLASS, "IPM.Note"),
                           (mail.PID_SUBJECT, msg.subject), (mail.PID_BODY, msg.body),
                           (mail.PID_SENDER_NAME, msg.sender),
                           (mail.PID_SENDER_EMAIL, msg.sender_email),
                           (mail.PID_DISPLAY_TO, msg.display_to),
                           (mail.PID_DISPLAY_CC, msg.display_cc),
                           (0x007D, "From: sender@example.com\r\nTo: reader@example.com\r\nCc: copy@example.com\r\n")):
            if key == mail.PID_BODY and self.gmail_ids and msg.subject.startswith("Mixed 00004 "):
                continue
            pc.set_unicode(key, value)
        if self.gmail_ids:
            number = int(msg.subject.split()[1])
            pc.set_unicode(0x1035, f"<mixed-{number}@example.com>")
        pc.set_long(mail.PID_MESSAGE_FLAGS, mail.MSGFLAG_READ)
        pc.set_bool(mail.PID_HAS_ATTACHMENTS, bool(msg.attachments))
        pc.set_binary(mail.PID_HTML_BODY, msg.html_body)
        data_bid, subs = pc.build_node(self._pst)
        subs = dict(subs)
        if msg.attachments:
            subs.update(self._build_attachments(msg))
        table = mail.TableContext()
        table.add_column(0x0C15, mail.PT_LONG)
        for key in (0x3001, 0x3002, 0x3003, 0x39FE):
            table.add_column(key, mail.PT_UNICODE)
        for role, name in enumerate(("reader", "copy", "hidden"), start=1):
            email = f"{name}@example.com"
            table.add_row(role, {0x0C15: role, 0x3001: name, 0x3002: "SMTP",
                                 0x3003: email, 0x39FE: email})
        bid, nested = table.build_node(self._pst)
        subs[0x0692] = (bid, nested) if nested else bid
        self._pst.add_node(msg.nid, data_bid, parent_nid=parent_nid, subnodes=subs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--profile", choices=("small", "large"), required=True)
    parser.add_argument("--seed", required=True)
    parser.add_argument("--gmail-ids", action="store_true", help="Add synthetic Internet Message-IDs")
    args = parser.parse_args()
    manifest_path = Path(str(args.output) + ".expected.json")
    if args.output.exists() or manifest_path.exists():
        parser.error("output or manifest already exists")
    mail.PSTFile = File
    if args.profile == "small":
        mail.PropertyContext = ExportProperties
    ndb.compute_crc = lambda data, seed=0: zlib.crc32(data, seed ^ 0xffffffff) ^ 0xffffffff
    count, attachments, size = (9, 3, 65536) if args.profile == "small" else (4101, 130, 8 * 1024 * 1024)
    store = Builder(store_name="Synthetic mixed")
    store.gmail_ids = args.gmail_ids
    folders = [store.add_folder(store.root, f"Mixed {i:02d}") for i in range(10 if args.profile == "large" else 1)]
    manifest = {"profile": args.profile, "seed": args.seed, "message_count": count,
                "attachment_count": attachments, "attachment_size": size, "messages": []}
    for i in range(count):
        marker = hashlib.sha256(f"{args.seed}:message:{i}".encode()).hexdigest()[:20]
        subject = f"Mixed {i:05d} {marker}"
        body = f"Synthetic message {i} marker {marker}. Café and lantern."
        html = f"<html><body><p>{body}</p><strong>Rich {marker}</strong></body></html>"
        folder = folders[i % len(folders)]
        msg = store.add_message(folder, subject=subject, body=body, sender="Synthetic Sender")
        msg.sender_email = "sender@example.com"
        msg.display_to = "reader"
        msg.display_cc = "copy"
        if args.gmail_ids and i == 4:
            html = f'<meta charset="utf-8"><p>{body}</p>'
        msg.html_body = html.encode("utf-8")
        entry = {"folder": folder.name, "subject": subject, "body": body, "html": html,
                 "sender_name": msg.sender, "sender_email": msg.sender_email,
                 "recipients": [{"role": role, "email": f"{name}@example.com"}
                                for role, name in (("to", "reader"), ("cc", "copy"), ("bcc", "hidden"))],
                 "attachments": []}
        if i < attachments:
            filename = f"payload-{i:05d}.bin"
            length = 0 if args.profile == "small" and i == 2 else size
            payload = hashlib.shake_256(f"{args.seed}:attachment:{i}".encode()).digest(length)
            store.add_attachment(msg, filename, payload)
            entry["attachments"].append({"filename": filename, "size": length,
                                         "sha256": hashlib.sha256(payload).hexdigest()})
        manifest["messages"].append(entry)
    data = store.build()
    manifest["pst_size"] = len(data)
    manifest["pst_sha256"] = hashlib.sha256(data).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("xb") as stream:
        stream.write(data)
    args.output.chmod(0o600)
    with manifest_path.open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    manifest_path.chmod(0o600)
    print(f"{args.output} {len(data)} {manifest['pst_sha256']}", flush=True)


if __name__ == "__main__":
    main()

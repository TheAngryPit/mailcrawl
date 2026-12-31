"""Generate a deterministic example using Ahright11/ost2pst at 0bc4ec0c810cc7b7a2a88e83ac11827f6c45da52."""
from pathlib import Path
import sys
import ostpst.messaging as m


class Properties(m.PropertyContext):
    def set_unicode(self, key, text):
        super().set_unicode(key, text)
        if key == m.PID_BODY:
            super().set_unicode(0x007D, "From: sender@example.com\r\nTo: reader@example.com\r\n")


class Builder(m.PstBuilder):
    def _build_attachments(self, message):
        nodes = super()._build_attachments(message)
        table = m.TableContext()
        table.add_column(0x0C15, m.PT_LONG)
        for key in (0x3001, 0x3002, 0x3003, 0x39FE):
            table.add_column(key, m.PT_UNICODE)
        for role, name in enumerate(("reader", "copy", "hidden"), start=1):
            email = f"{name}@example.com"
            table.add_row(role, {0x0C15: role, 0x3001: name, 0x3002: "SMTP",
                                 0x3003: email, 0x39FE: email})
        bid, subs = table.build_node(self._pst)
        nodes[0x0692] = (bid, subs) if subs else bid
        return nodes


m.PropertyContext = Properties
builder = Builder(store_name="Synthetic")
folder = builder.add_folder(builder.root, "Receipts")
message = builder.add_message(folder, subject="Receipt", body="Peaches", sender="Sender")
message.sender_email = "sender@example.com"
message.display_to = "reader"
message.display_cc = "copy"
builder.add_attachment(message, "receipt.txt", b"sample")
Path(sys.argv[1]).write_bytes(builder.build())

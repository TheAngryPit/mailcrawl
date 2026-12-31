import hashlib
from pathlib import Path
import struct
import sys

from ostpst import messaging as m


class Table(m.TableContext):
    def build_node(self, pst):
        if m.PID_ATTACH_METHOD in self._colindex and large:
            for key in range(0x6000, 0x6004):
                self.add_column(key, m.PT_LONG)
        return super().build_node(pst)


class File(m.PSTFile):
    def add_hn(self, blocks):
        if len(blocks) > 1:
            if blocks[0][2:4] == b"\xec\x7c":
                self.tables.append(len(blocks))
                if len(self.tables) == corrupt:
                    data = bytearray(blocks[0])
                    struct.pack_into("<I", data, 4, 0xffff0020)
                    blocks[0] = bytes(data)
            else:
                # TC rows end before the block trailer. Fill unused bytes with a nonzero marker.
                self.matrices.append(len(blocks))
                blocks = [b.ljust(8176, b"\xa5") for b in blocks[:-1]] + blocks[-1:]
        return super().add_hn(blocks)


class Builder(m.PstBuilder):
    def _build_attachments(self, message):
        nodes = super()._build_attachments(message)
        table = Table()
        table.add_column(0x0c15, m.PT_LONG)
        table.add_column(0x3003, m.PT_UNICODE)
        if not large:
            for key in (0x3001, 0x3002, 0x39fe):
                table.add_column(key, m.PT_UNICODE)
        for i in range(512 if large else 128):
            email = f"user{i:03}@example.com"
            values = {0x0c15: i % 3 + 1, 0x3003: email}
            if not large:
                values.update({0x3001: f"Destinatário {i:03}", 0x3002: "SMTP", 0x39fe: email})
            table.add_row(i + 1, values)
        bid, subs = table.build_node(self._pst)
        nodes[0x0692] = (bid, subs) if subs else bid
        return nodes


m.TableContext = Table
m.PSTFile = File
for name, large, corrupt in (
    ("tables", False, 0), ("matrices", True, 0),
    ("bad-attachment-table", False, 1), ("bad-recipient-table", False, 2),
):
    builder = Builder(store_name="Synthetic")
    builder._pst.tables = []
    builder._pst.matrices = []
    folder = builder.add_folder(builder.root, "Synthetic")
    msg = builder.add_message(folder, subject=name, body="Synthetic sequoia", sender="sender@example.com")
    for i in range(224 if large else 128):
        builder.add_attachment(msg, f"synthetic-attachment-{i:03}-original.bin", f"payload-{i:03}".encode())
    blob = builder.build()
    if len(builder._pst.tables) != 2 or len(builder._pst.matrices) != (2 if large else 0):
        raise ValueError((name, builder._pst.tables, builder._pst.matrices))
    with (Path(sys.argv[1]) / f"{name}.pst").open("xb") as f:
        f.write(blob)
    print(name, hashlib.sha256(blob).hexdigest(), builder._pst.tables, builder._pst.matrices)

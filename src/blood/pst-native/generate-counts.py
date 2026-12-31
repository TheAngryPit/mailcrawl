import hashlib
from pathlib import Path
import struct
import sys

from ostpst import messaging as mail


class File(mail.PSTFile):
    def _build_subnode_block(self, subnodes):
        # A Unicode SLBLOCK has an 8-byte header and 24-byte entries.
        capacity = (8176 - 8) // 24
        keys = sorted(subnodes)
        if len(keys) <= capacity:
            return super()._build_subnode_block(subnodes)
        children = []
        for i in range(0, len(keys), capacity):
            group = keys[i:i + capacity]
            leaf = super()._build_subnode_block({key: subnodes[key] for key in group})
            children.append(struct.pack("<QQ", group[0], leaf))
        header = struct.pack("<BBHI", 2, 1, len(children), 0)
        return self.add_block(header + b"".join(children), internal=True)

    def add_hn(self, blocks):
        if len(blocks) > 1 and blocks[0][2:4] != b"\xec\x7c":
            blocks = [block.ljust(8176, b"\xa5") for block in blocks[:-1]] + blocks[-1:]
        return super().add_hn(blocks)


mail.PSTFile = File
for count in (256, 257, 512, 1024, 1025):
    name = f"counts-{count}"
    builder = mail.PstBuilder(store_name="Synthetic")
    folder = builder.add_folder(builder.root, "Synthetic")
    msg = builder.add_message(folder, subject=name, body="synthetic marigold", sender="sender@example.com")
    for slot in range(count):
        builder.add_attachment(msg, f"part-{slot:04}.bin", f"payload-{slot:04}".encode())
    data = builder.build()
    with (Path(sys.argv[1]) / f"{name}.pst").open("xb") as stream:
        stream.write(data)
    print(name, hashlib.sha256(data).hexdigest())

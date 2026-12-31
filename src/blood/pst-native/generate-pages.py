import hashlib
from pathlib import Path
import struct
import sys
import zlib

from ostpst import messaging as mail


def compressed(text):
    prefix = br"{\rtf1\ansi"
    suffix = (" " + text + "}").encode("ascii")
    size = len(prefix) + len(suffix)
    # Copy the initial RTF prefix from dictionary position zero, then emit literals.
    tokens = [bytes((0, len(prefix) - 2)), *(bytes([b]) for b in suffix)]
    tokens.append(struct.pack(">H", ((207 + size) % 4096) << 4))
    data = bytearray()
    for start in range(0, len(tokens), 8):
        group = tokens[start:start + 8]
        data.append(sum(1 << i for i, token in enumerate(group) if len(token) == 2))
        data.extend(b"".join(group))
    crc = zlib.crc32(data, 0xffffffff) ^ 0xffffffff
    return struct.pack("<II4sI", len(data) + 12, size, b"LZFu", crc) + data


class Properties(mail.PropertyContext):
    def build_node(self, pst):
        if mail.PID_MESSAGE_CLASS in self._props:
            if label in ("pages", "bad-page"):
                body = self._props.pop(mail.PID_BODY)
                for key in range(0x6000, 0x6004):
                    self.set_binary(key, bytes([key % 256]) * 3200)
                for key in range(0x6100, 0x6300):
                    self.set_long(key, key)
                self._props[mail.PID_BODY] = body
                if label == "bad-page":
                    self._props[mail.PID_BODY] = (mail.PT_UNICODE, struct.pack("<I", 0x7fff0020), False)
            elif label == "external":
                self.set_unicode(mail.PID_BODY, "synthetic " * 1200 + "zephyr")
            else:
                self._props.pop(mail.PID_BODY)
                text = "cobalt lantern" if label != "long-rtf" else "lantern " * 1200 + "sapphire"
                if label == "formatted":
                    text = r"{\fonttbl{\f0 Hiddenfont;}}Cobalt {\b lantern}\par {\*\hidden skipmarker}harbor"
                if label in ("rtf-japanese", "rtf-truncated"):
                    encoded = "東京".encode("cp932")
                    if label == "rtf-truncated":
                        encoded = encoded[:-1]
                    text = r"\ansicpg932 " + "".join(f"\\'{byte:02x}" for byte in encoded)
                data = bytearray(compressed(text))
                if label == "bad-rtf":
                    data[12] ^= 1
                self.set_binary(0x1009, data)
        return super().build_node(pst)


mail.PropertyContext = Properties
output = Path(sys.argv[1])
for label in ("pages", "external", "lzfu", "formatted", "long-rtf", "rtf-japanese", "rtf-truncated", "bad-rtf", "bad-page"):
    builder = mail.PstBuilder(store_name="Synthetic")
    folder = builder.add_folder(builder.root, "Synthetic")
    builder.add_message(folder, subject=label, body="Última página magnolia", sender="sender@example.com")
    blob = builder.build()
    path = output / (label + ".pst")
    with path.open("xb") as f:
        f.write(blob)
    print(label, hashlib.sha256(blob).hexdigest())

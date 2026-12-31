import hashlib
from pathlib import Path
import struct
import sys

from ostpst import messaging as mail


class Properties(mail.PropertyContext):
    def build_node(self, pst):
        if mail.PID_ATTACH_METHOD in self._props:
            fields = (mail.PID_ATTACH_FILENAME, mail.PID_ATTACH_LONG_FILENAME)
        elif mail.PID_MESSAGE_CLASS in self._props:
            fields = (mail.PID_SUBJECT, mail.PID_BODY, mail.PID_SENDER_NAME)
        else:
            fields = ()
        if fields:
            self.set_long(0x3FFD, codepage)
            for prop in fields:
                _, value, _ = self._props[prop]
                text = value.decode("utf-16-le")
                encoded = text.encode(encoding)
                if label == "string8-932-truncated" and prop == mail.PID_SUBJECT:
                    encoded = b"\x82"
                self._props[prop] = (0x001E, encoded + b"\0", True)
        return super().build_node(pst)


class Recipients(mail.TableContext):
    def _encode_cell(self, heap, col, value):
        if col.ptype == 0x001E:
            return struct.pack("<I", heap.alloc(value.encode(encoding)))
        return super()._encode_cell(heap, col, value)


class Builder(mail.PstBuilder):
    def _build_attachments(self, msg):
        nodes = super()._build_attachments(msg)
        table = Recipients()
        table.add_column(0x0C15, mail.PT_LONG)
        table.add_column(0x3001, 0x001E)
        table.add_column(0x3003, mail.PT_UNICODE)
        table.add_row(1, {0x0C15: 1, 0x3001: "Inês €", 0x3003: "reader@example.com"})
        bid, subs = table.build_node(self._pst)
        nodes[0x0692] = (bid, subs) if subs else bid
        return nodes


mail.PropertyContext = Properties
output = Path(sys.argv[1])
for label, codepage, encoding, subject, body, sender in (
    ("string8-1252", 1252, "cp1252", "Preço € café", "Ação amanhã €", "João €"),
    ("string8-932", 932, "cp932", "件名", "本文", "送信者"),
    ("string8-1251", 1251, "cp1251", "Привет", "Письмо завтра", "Иван"),
    ("string8-1253", 1253, "cp1253", "Καλημέρα", "Γράμμα αύριο", "Νίκος"),
    ("string8-1254", 1254, "cp1254", "Merhaba", "Yarın görüşürüz", "Çağla"),
    ("string8-1250", 1250, "cp1250", "Zażółć", "Później wrócę", "Łukasz"),
    ("string8-1255", 1255, "cp1255", "שלום", "מכתב מחר", "דני"),
    ("string8-1256", 1256, "cp1256", "مرحبا", "رسالة غدا", "علي"),
    ("string8-1257", 1257, "cp1257", "Žodis", "Laiškas rytoj", "Ąžuolas"),
    ("string8-1258", 1258, "cp1258", "Đêm", "Ngày mai", "Hà"),
    ("string8-874", 874, "cp874", "สวัสดี", "จดหมาย", "มานะ"),
    ("string8-936", 936, "gbk", "你好", "明天见", "小明"),
    ("string8-950", 950, "cp950", "您好", "明天見", "小華"),
    ("string8-949", 949, "cp949", "안녕하세요", "내일 만나요", "민수"),
    ("string8-65001", 65001, "utf-8", "Olá 世界", "Amanhã 🌍", "João"),
    ("string8-932-truncated", 932, "cp932", "件名", "本文", "送信者"),
    ("string8-unknown", 99999, "ascii", "Subject", "Body", "Sender"),
):
    builder = Builder(store_name="Synthetic")
    folder = builder.add_folder(builder.root, "Synthetic")
    msg = builder.add_message(folder, subject=subject, body=body, sender=sender)
    if codepage == 1252:
        builder.add_attachment(msg, "fatura-€.txt", b"synthetic")
    data = builder.build()
    with (output / f"{label}.pst").open("xb") as stream:
        stream.write(data)
    print(label, hashlib.sha256(data).hexdigest())

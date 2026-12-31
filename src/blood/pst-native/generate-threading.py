import hashlib
from pathlib import Path
import sys

from ostpst import messaging as mail


MESSAGE_ID = 0x1035
IN_REPLY_TO = 0x1042
REFERENCES = 0x1039

CASES = {
    "Root": {MESSAGE_ID: ("unicode", "<root@example.com>")},
    "Reply": {
        MESSAGE_ID: ("string8", "<café@example.com>"),
        IN_REPLY_TO: ("unicode", "<root@example.com>"),
        REFERENCES: ("string8", "<root@example.com>"),
    },
    "Follow-up": {
        MESSAGE_ID: ("unicode", "<followup@example.com>"),
        REFERENCES: ("string8", "<root@example.com> <café@example.com>"),
    },
    "No threading fields": {},
    "Wrong type": {
        MESSAGE_ID: ("long", 42),
        IN_REPLY_TO: ("string8", "<root@example.com>"),
        REFERENCES: ("unicode", "<root@example.com> <café@example.com>"),
    },
}


class Properties(mail.PropertyContext):
    def build_node(self, pst):
        if mail.PID_MESSAGE_CLASS in self._props:
            subject = self._props[mail.PID_SUBJECT][1].decode("utf-16-le").rstrip("\0")
            self.set_long(0x3FFD, 1252)
            for prop, (kind, value) in CASES[subject].items():
                if kind == "unicode":
                    self.set_unicode(prop, value)
                elif kind == "string8":
                    self._props[prop] = (0x001E, value.encode("cp1252") + b"\0", True)
                else:
                    self.set_long(prop, value)
        return super().build_node(pst)


mail.PropertyContext = Properties
output = Path(sys.argv[1])
for filename, subjects in (
    ("threading.pst", ("Root", "Reply", "Follow-up", "No threading fields")),
    ("threading-wrong-type.pst", ("Wrong type",)),
):
    builder = mail.PstBuilder(store_name="Synthetic")
    folder = builder.add_folder(builder.root, "Synthetic")
    for subject in subjects:
        builder.add_message(folder, subject=subject, body="Synthetic message", sender="Synthetic")
    data = builder.build()
    with (output / filename).open("xb") as stream:
        stream.write(data)
    print(filename, hashlib.sha256(data).hexdigest())

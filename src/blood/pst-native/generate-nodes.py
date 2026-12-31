import hashlib
from pathlib import Path
import sys

from ostpst.messaging import PstBuilder


def generate(kind, count):
    builder = PstBuilder(store_name="Synthetic")
    for i in range(64):
        folder = builder.add_folder(builder.root, f"F{i}")
        if kind == "folders":
            for j in range(62 if i == 0 and count == 4096 else 63):
                builder.add_folder(folder, f"Leaf {i}-{j}")
            continue
        messages = count - 65 if kind == "nodes" else count
        width, extra = divmod(messages, 64)
        for j in range(width + int(i >= 64 - extra)):
            message = builder.add_message(
                folder, subject=f"Synthetic {i} {j}", body="lab sample",
                sender="sender@example.com",
            )
            if not j:
                builder.add_attachment(message, "small.txt", b"fixture")
    if kind == "folders":
        builder.add_message(folder, subject="Leaf report", body="lab sample")
    return builder.build()


for kind in ("nodes", "messages", "folders"):
    for count in (4096, 4097):
        data = generate(kind, count)
        path = Path(sys.argv[1]) / f"{kind}-{count}.pst"
        with path.open("xb") as stream:
            stream.write(data)
        print(path.name, len(data), hashlib.sha256(data).hexdigest(), flush=True)

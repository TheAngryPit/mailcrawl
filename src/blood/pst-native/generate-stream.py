#!/usr/bin/env python3
"""Build synthetic PSTs with ost2pst 0bc4ec0c810cc7b7a2a88e83ac11827f6c45da52."""
import gc
import hashlib
from pathlib import Path
import sys
import zlib

import ostpst.messaging as mail
from ostpst import ndb


class File(ndb.PSTFile):
    def _make_xblock(self, child_bids, level, total):
        if level == 1:
            children = set(child_bids)
            total = sum(len(b.payload) for b in self._blocks if b.bid in children)
        return super()._make_xblock(child_bids, level, total)


def generate(directory, count, mib):
    store = mail.PstBuilder(store_name="Synthetic")
    folder = store.add_folder(store.root, "Stream")
    block = bytes(range(256)) * (4096 * mib)
    if mib == 128:
        block = bytearray(block)
        for offset in range(0, len(block), 8192):
            block[offset:offset+4] = offset.to_bytes(4, "little")
        block = bytes(block)
    for i in range(count):
        message = store.add_message(folder, subject=f"Stream {i}", body=f"synthetic lantern {i}",
                                    sender="sender@example.com")
        store.add_attachment(message, "bytes.bin", block + i.to_bytes(4, "little"))
    del block
    path = directory / f"stream-{count}x{mib}.pst"
    data = store.build()
    path.write_bytes(data)
    path.chmod(0o600)
    print(path.name, len(data), hashlib.sha256(data).hexdigest(), flush=True)


if __name__ == "__main__":
    mail.PSTFile = File
    ndb.compute_crc = lambda data, seed=0: zlib.crc32(data, seed ^ 0xffffffff) ^ 0xffffffff
    target = Path(sys.argv[1])
    target.mkdir(exist_ok=True)
    cases = [(1, 128)]
    if not sys.argv[2:]:
        cases.extend([(1, 64), (32, 8), (1, 512), (64, 8)])
    elif sys.argv[2:] != ["--boundary-only"]:
        raise SystemExit("usage: generate-stream.py DIRECTORY [--boundary-only]")
    for count, size in cases:
        generate(target, count, size)
        gc.collect()

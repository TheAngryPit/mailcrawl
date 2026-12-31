#!/usr/bin/env python3
"""Generate synthetic scale PSTs with a pinned, unmodified local ost2pst checkout."""

import os
from pathlib import Path
import struct
import subprocess
import sys
import time
import zlib

PIN = "0bc4ec0c810cc7b7a2a88e83ac11827f6c45da52"
if len(sys.argv) != 4:
    raise SystemExit("usage: python3 -B generate-million.py OST2PST OUTPUT COUNT")
checkout = Path(sys.argv[1]).resolve(strict=True)
revision = subprocess.check_output(
    ["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True
).strip()
dirty = subprocess.check_output(
    ["git", "-C", str(checkout), "status", "--porcelain", "--untracked-files=all"],
    text=True,
)
if revision != PIN or dirty:
    raise SystemExit("ost2pst checkout must be clean and at " + PIN)
output = Path(sys.argv[2])
count = int(sys.argv[3])
if count not in (100, 10000, 50000, 1000000, 2000000) or output.exists():
    raise SystemExit(
        "COUNT must be 100, 10000, 50000, 1000000 or 2000000 and OUTPUT must not exist"
    )
sys.path.insert(0, str(checkout))
from ostpst import primitives as P, ndb as N, messaging as M
from ostpst.ltp import PropertyContext, PT_LONG, PT_BOOLEAN, PT_UNICODE, PT_TIME
from ostpst.tc import TableContext


def crc(data, seed=0):
    return zlib.crc32(data, seed ^ 0xFFFFFFFF) ^ 0xFFFFFFFF


P.compute_crc = N.compute_crc = crc


class Sink:
    def __init__(self, write):
        self.write = write

    def append(self, item):
        self.write(*item)


class DiskPST(N.PSTFile):
    def __init__(self, path):
        super().__init__()
        self.f = open(path, "x+b")
        os.chmod(path, 0o600)
        self.alloc = N._Allocator()
        self.entries = []
        self._blocks = self

    def append(self, item):
        self.block(item)

    def put(self, off, data):
        self.f.seek(off)
        self.f.write(data)

    def block(self, blk):
        cb = len(blk.payload)
        slot = P.block_aligned_size(cb)
        ib = self.alloc.alloc(slot)
        trailer = P.pack_block_trailer(cb, ib, blk.bid, blk.payload)
        self.put(ib, blk.payload + bytes(slot - cb - P.BLOCK_TRAILER_SIZE) + trailer)
        self.entries.append((blk.bid, ib, cb))

    def finish_tree(self, records, kind, entry_size):
        capacity = N.BT_PAGE_CAPACITY // entry_size
        pages = []
        sink = Sink(self.put)
        for start in range(0, len(records), capacity):
            group = records[start : start + capacity]
            bid = self._alloc_page_bid()
            off = self.alloc.alloc(P.PAGE_SIZE)
            if kind == P.PTYPE_NBT:
                entries = [self._nbt_leaf_bytes(n) for n in group]
                key = group[0].nid
            else:
                entries = [struct.pack("<QQHHI", b, o, c, 1, 0) for b, o, c in group]
                key = group[0][0]
            N._write_btpage(sink, off, bid, kind, entries, entry_size, len(group), 0)
            pages.append((key, bid, off))
        level = 1
        while len(pages) > 1:
            parents = []
            for i in range(0, len(pages), 20):
                group = pages[i : i + 20]
                bid = self._alloc_page_bid()
                off = self.alloc.alloc(P.PAGE_SIZE)
                N._write_btpage(
                    sink,
                    off,
                    bid,
                    kind,
                    [struct.pack("<QQQ", *p) for p in group],
                    24,
                    len(group),
                    level,
                )
                parents.append((group[0][0], bid, off))
            pages = parents
            level += 1
        return pages[0][1:]

    def finish(self):
        self._nodes.sort(key=lambda n: n.nid)
        nbt = self.finish_tree(self._nodes, P.PTYPE_NBT, N.NBT_LEAF_SIZE)
        self._nodes.clear()
        self.entries.sort(key=lambda e: e[0])
        bbt = self.finish_tree(self.entries, P.PTYPE_BBT, N.BBT_LEAF_SIZE)
        self.entries.clear()
        eof = self.alloc.cursor
        for off in self.alloc.amap_offsets:
            body = bytes(P.PAGE_SIZE - P.PAGE_TRAILER_SIZE)
            self.put(off, body + P.pack_page_trailer(P.PTYPE_AMAP, off, 0, body))
        self.put(0, self._build_header(eof, self.alloc.amap_offsets[-1], nbt, bbt))
        self.f.truncate(eof)
        self.f.close()


def emit_shallow(b, f, parent):
    pc = PropertyContext()
    pc.set_unicode(M.PID_DISPLAY_NAME, f.name)
    pc.set_long(M.PID_CONTENT_COUNT, len(f.messages))
    pc.set_long(M.PID_CONTENT_UNREAD, 0)
    pc.set_bool(M.PID_SUBFOLDERS, bool(f.subfolders))
    bid, subs = pc.build_node(b._pst)
    b._pst.add_node(f.nid, bid, parent_nid=parent, subnodes=subs)
    hier = TableContext()
    hier.add_column(M.PID_DISPLAY_NAME, PT_UNICODE)
    hier.add_column(M.PID_CONTENT_COUNT, PT_LONG)
    hier.add_column(M.PID_SUBFOLDERS, PT_BOOLEAN)
    for sub in f.subfolders:
        hier.add_row(
            sub.nid,
            {
                M.PID_DISPLAY_NAME: sub.name,
                M.PID_CONTENT_COUNT: sub.emitted_count,
                M.PID_SUBFOLDERS: bool(sub.subfolders),
            },
        )
    b._emit_table(P.NID_TYPE_HIERARCHY_TABLE, f.index, hier)
    contents = TableContext()
    contents.add_column(M.PID_MESSAGE_DELIVERY_TIME, PT_TIME)
    contents.add_column(M.PID_MESSAGE_FLAGS, PT_LONG)
    for msg in f.messages:
        contents.add_row(
            msg.nid,
            {M.PID_MESSAGE_DELIVERY_TIME: 0, M.PID_MESSAGE_FLAGS: M.MSGFLAG_READ},
        )
    b._emit_table(P.NID_TYPE_CONTENTS_TABLE, f.index, contents)
    b._emit_table(P.NID_TYPE_ASSOC_CONTENTS_TABLE, f.index, TableContext())
    for msg in f.messages:
        b._emit_message(msg, parent_nid=f.nid)
    f.emitted_count = len(f.messages)
    f.messages.clear()


def main(path, count):
    started = time.monotonic()
    b = M.PstBuilder()
    b._pst = DiskPST(path)
    store = PropertyContext()
    store.set_unicode(M.PID_DISPLAY_NAME, "Synthetic Example")
    store.set_binary(0x0FF9, b"\x01\x02\x03\x04")
    b._pst.add_node(P.NID_MESSAGE_STORE, b._pst.add_block(store.serialise()))
    leaves = (count + 99) // 100
    groups = (leaves + 99) // 100
    number = 0
    for g in range(groups):
        group = b.add_folder(b.root, f"Group {g + 1:04d}")
        for j in range(min(100, leaves - g * 100)):
            folder = b.add_folder(group, f"Folder {g * 100 + j + 1:05d}")
            for _ in range(min(100, count - number)):
                number += 1
                if count == 100 and number == 1:
                    b.add_message(
                        folder,
                        subject='Reunião 📬 "Lisboa"',
                        body="Amanhã em 東京 example.com",
                    )
                else:
                    b.add_message(
                        folder,
                        subject=f"Synthetic message {number:07d}",
                        body="Synthetic example.com",
                    )
            emit_shallow(b, folder, group.nid)
        emit_shallow(b, group, b.root.nid)
        print(f"{number}/{count} {time.monotonic() - started:.1f}s", flush=True)
    emit_shallow(b, b.root, b.root.nid)
    print("writing indexes", flush=True)
    b._pst.finish()
    print(
        f"done {path} {os.path.getsize(path)} bytes {time.monotonic() - started:.1f}s",
        flush=True,
    )


if __name__ == "__main__":
    main(str(output), count)

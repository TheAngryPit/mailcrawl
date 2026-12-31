import hashlib
from pathlib import Path
import struct
import sys

from ostpst import messaging, ndb, primitives, tc
from ostpst.crc import compute_crc


class AnsiFile(ndb.PSTFile):
    def _make_xblock(self, bids, level, total):
        data = struct.pack('<BBHI', 1, level, len(bids), total)
        data += b''.join(struct.pack('<I', bid) for bid in bids)
        return self.add_block(data, internal=True)

    def _build_subnode_block(self, subnodes):
        data = bytearray(struct.pack('<BBH', 2, 0, len(subnodes)))
        for nid, value in sorted(subnodes.items()):
            if isinstance(value, tuple):
                bid, nested = value
                sub = self._build_subnode_block(nested) if nested else 0
            else:
                bid, sub = value, 0
            data.extend(struct.pack('<III', nid, bid, sub))
        return self.add_block(data, internal=True)

    def build(self):
        cursor = 0x4400
        chunks = []
        maps = []
        span = 500 * 8 * 64

        def alloc(size):
            nonlocal cursor
            if (cursor - 0x4400) % span == 0:
                maps.append(cursor)
                cursor += 512
            position = (cursor - 0x4400) % span
            if position + size > span:
                cursor += span - position
                maps.append(cursor)
                cursor += 512
            start = cursor
            cursor += size
            return start

        def page(kind, entries, entry_size, level):
            bid = self._alloc_page_bid()
            offset = alloc(512)
            data = bytearray(500)
            for i, entry in enumerate(entries):
                data[i * entry_size:i * entry_size + len(entry)] = entry
            data[496:500] = bytes((len(entries), 496 // entry_size, entry_size, level))
            trailer = struct.pack('<BBHII', kind, kind, primitives.compute_sig(offset, bid), bid, compute_crc(data))
            chunks.append((offset, bytes(data) + trailer))
            return bid, offset

        def tree(items, size, kind):
            pages = []
            for i in range(0, len(items), 496 // size):
                group = items[i:i + 496 // size]
                bid, offset = page(kind, [v for _, v in group], size, 0)
                pages.append((group[0][0], bid, offset))
            level = 1
            while len(pages) > 1:
                new = []
                for i in range(0, len(pages), 496 // 12):
                    group = pages[i:i + 496 // 12]
                    bid, offset = page(kind, [struct.pack('<III', *entry) for entry in group], 12, level)
                    new.append((group[0][0], bid, offset))
                pages = new
                level += 1
            return pages[0][1:]

        blocks = []
        for block in self._blocks:
            count = len(block.payload)
            size = (count + 12 + 63) & ~63
            offset = alloc(size)
            block.ib = offset
            data = bytearray(size)
            data[:count] = block.payload
            data[-12:] = struct.pack('<HHII', count, primitives.compute_sig(offset, block.bid), block.bid, compute_crc(block.payload))
            chunks.append((offset, bytes(data)))
            blocks.append((block.bid, offset, count))
        nodes = sorted(self._nodes, key=lambda n: n.nid)
        nbt = tree([(n.nid, struct.pack('<IIII', n.nid, n.data_bid, n.sub_bid, n.parent_nid)) for n in nodes], 16, 0x81)
        bbt = tree([(bid, struct.pack('<IIHH', bid, offset, size, 1)) for bid, offset, size in sorted(blocks)], 12, 0x80)
        data = bytearray(cursor)
        for offset in maps:
            body = bytes(500)
            trailer = struct.pack('<BBHII', 0x84, 0x84, 0, offset, compute_crc(body))
            data[offset:offset + 512] = body + trailer
        for offset, chunk in chunks:
            data[offset:offset + len(chunk)] = chunk
        header = bytearray(512)
        header[:4] = b'!BDN'
        struct.pack_into('<HHHBB', header, 8, 0x4d53, VERSION, 19, 1, 1)
        struct.pack_into('<III', header, 24, self._next_block_bid, self._next_page_bid, 1)
        for i in range(32):
            struct.pack_into('<I', header, 36 + i * 4, primitives.make_nid(i, 0x8000))
        struct.pack_into('<II', header, 168, len(data), maps[-1])
        struct.pack_into('<IIII', header, 184, *nbt, *bbt)
        header[204:460] = b'\xff' * 256
        header[460] = 0x80
        struct.pack_into('<I', header, 4, compute_crc(header[8:479]))
        data[:512] = header
        return bytes(data)


original_bth = tc.build_bth


def ansi_row_index(heap, key_width, value_width, records):
    if key_width == 4 and value_width == 4:
        records = [(key, struct.pack('<H', struct.unpack('<I', value)[0]))
                   for key, value in records]
        value_width = 2
    return original_bth(heap, key_width, value_width, records)


def write_fixture(name, data):
    with (output / name).open('xb') as f:
        f.write(data)
    print(name, len(data), hashlib.sha256(data).hexdigest(), flush=True)


tc.build_bth = ansi_row_index
messaging.PSTFile = AnsiFile
output = Path(sys.argv[1])
for VERSION in (14, 15):
    store = messaging.PstBuilder(store_name='Synthetic ANSI')
    folder = store.add_folder(store.root, 'Archive')
    for i in range(35):
        message = store.add_message(folder, subject=f'ANSI {VERSION} synthetic {i}', body='Synthetic willow body', sender='sender@example.com')
        if i == 0:
            store.add_attachment(message, 'synthetic.bin', bytes(range(256)) * 80)
    data = store.build()
    write_fixture(f'ansi-{VERSION}.pst', data)

broken = bytearray(data)
root_offset = struct.unpack_from('<I', data, 188)[0]
broken[root_offset + 496] = 0xff
write_fixture('ansi-bad-page.pst', broken)

block = next(b for b in store._pst._blocks if len(b.payload) == 8176)
broken = bytearray(data)
trailer_end = block.ib + ((len(block.payload) + 12 + 63) & ~63)
broken[trailer_end - 1] ^= 1
write_fixture('ansi-bad-block.pst', broken)

broken = bytearray(data)
struct.pack_into('<H', broken, 10, 16)
struct.pack_into('<I', broken, 4, compute_crc(broken[8:479]))
write_fixture('ansi-v16.pst', broken)

#!/usr/bin/env python3
"""Synthetic attachment fixtures using ostpst revision 0bc4ec0c810cc7b7a2a88e83ac11827f6c45da52."""
import hashlib
import struct
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import ostpst.messaging as m


class Builder(m.PstBuilder):
    def _build_attachments(self, msg):
        if not hasattr(msg, 'method'):
            return super()._build_attachments(msg)
        method = msg.method
        pc = m.PropertyContext()
        pc.set_long(m.PID_ATTACH_METHOD, method)
        pc.set_unicode(m.PID_ATTACH_LONG_FILENAME, 'fixture.bin')
        if method == 6 and msg.body == 'Valid OLE':
            oid = m.P.make_nid(m.P.NID_TYPE_LTP, 7)
            pc._props[m.PID_ATTACH_DATA] = (0x000d, struct.pack('<II', oid, 0), True)
        elif method in (2, 3, 4, 7):
            pc.set_unicode(0x370d, 'https://example.com/never-fetch')
        else:
            pc.set_binary(m.PID_ATTACH_DATA, b'not a supported storage')
        bid, subs = pc.build_node(self._pst)
        if method == 6 and msg.body == 'Valid OLE':
            subs[oid] = self._pst.add_block(b'Synthetic opaque object bytes')
        aid = m.P.make_nid(m.P.NID_TYPE_ATTACHMENT, 0x20)
        table = m.TableContext()
        table.add_column(m.PID_DISPLAY_NAME, m.PT_UNICODE)
        table.add_column(m.PID_ATTACH_METHOD, m.PT_LONG)
        table.add_row(aid, {m.PID_DISPLAY_NAME: 'fixture.bin', m.PID_ATTACH_METHOD: method})
        tid, tsubs = table.build_node(self._pst)
        return {aid: (bid, subs) if subs else bid,
                m.NID_ATTACHMENT_TABLE: (tid, tsubs) if tsubs else tid}


def build(label, output):
    b = Builder(store_name='Synthetic')
    folders = [b.add_folder(b.root, name) for name in ('Orders', 'Research', 'Travel', 'Projects')]
    if label == 'references':
        cases = [(i, f'Attachment method {method}', method) for i, method in enumerate((2, 3, 4, 7))]
    else:
        cases = [(0, {'empty': 'Empty attachment', 'ole': 'Valid OLE', 'unknown': 'Unknown attachment',
                      'bad-ole': 'Invalid OLE'}[label],
                  {'empty': None, 'ole': 6, 'unknown': 99, 'bad-ole': 6}[label])]
    for i, body, method in cases:
        msg = b.add_message(folders[i], subject='Synthetic', body=body, sender='noreply@example.com')
        if method is not None:
            msg.method = method
        b.add_attachment(msg, 'fixture.bin' if method is not None else 'item.bin', b'')
    blob = b.build()
    (output / (label + '.pst')).write_bytes(blob)
    print(label, hashlib.sha256(blob).hexdigest())


output = Path(sys.argv[2])
output.mkdir(exist_ok=True)
for label in ('references', 'empty', 'ole', 'unknown', 'bad-ole'):
    build(label, output)

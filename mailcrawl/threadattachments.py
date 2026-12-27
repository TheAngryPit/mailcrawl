# SPDX-License-Identifier: MIT
"""Attachment names for one thread in their original message order."""

import sqlite3


def attachment_names(
    conn: sqlite3.Connection, thread_pk: int, message_pks: list[int], *, include_mime: bool = False
) -> dict[int, list[tuple[str, str | None]]]:
    if not message_pks:
        return {}
    if len(message_pks) == 1:
        where, key = "msg_pk = ?", message_pks[0]
    else:
        where, key = "msg_pk IN (SELECT msg_pk FROM messages WHERE thread_pk = ?)", thread_pk
    mime = "mime_type" if include_mime else "NULL"
    rows = conn.execute(
        f"SELECT msg_pk, filename, {mime} FROM attachments WHERE {where}"
        " AND filename IS NOT NULL AND filename <> '' ORDER BY att_pk",
        (key,),
    )
    result: dict[int, list[tuple[str, str | None]]] = {}
    for msg_pk, filename, mime in rows:
        result.setdefault(int(msg_pk), []).append((str(filename), mime))
    return result

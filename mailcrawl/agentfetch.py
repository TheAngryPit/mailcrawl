# SPDX-License-Identifier: MIT
"""Agent-fetch intake through Executor (ADR 0002).

This is the one module that reaches Executor. It runs `executor call` with Gmail's list, get and label-list
tools only, checks every answer against the shape below, and keeps each message's original bytes.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import subprocess
from pathlib import Path

from mailcrawl.clock import as_of
from mailcrawl.contract import LabelRec, MessageRec, infer_kind
from mailcrawl.eml import eml_record
from mailcrawl.inputio import MAX_MESSAGE_BYTES
from mailcrawl.paths import UsageError, ensure_private_directory
from mailcrawl.store import UnsupportedSchema
from mailcrawl.textnorm import chosen_stamp

GMAIL = "tools.google.api.gmail.users."
LIST = GMAIL + "gmailUsersMessagesList"
GET = GMAIL + "gmailUsersMessagesGet"
LABELS = GMAIL + "gmailUsersLabelsList"
MAX_RESULTS = 500
CALL_SECONDS = 120


def fetch(executor: str, account_id: str, max_results: int, raw_dir: Path) -> tuple[tuple[LabelRec, ...], tuple[MessageRec, ...]]:
    if not 1 <= max_results <= MAX_RESULTS:
        raise UsageError(f"max must be 1 to {MAX_RESULTS}")
    labels = _labels(_call(executor, LABELS, {"accountId": account_id, "input": {"path": {"userId": "me"}}}))
    listed = _call(executor, LIST, {"accountId": account_id, "input": {"path": {"userId": "me"}, "query": {"maxResults": max_results}}})
    ids = _listed_ids(listed)
    fetched = []
    for message_id in ids[:max_results]:
        got = _call(executor, GET, {"accountId": account_id, "input": {"path": {"userId": "me", "id": message_id}, "query": {"format": "raw"}}})
        fetched.append(_message(got, message_id, raw_dir))
    ensure_private_directory(raw_dir)
    for record, data in fetched:
        _keep(Path(record.raw_path), data)
    return labels, tuple(record for record, _ in fetched)


def _call(executor: str, path: str, payload: dict) -> dict:
    try:
        done = subprocess.run(
            [executor, "call", path, "--input", json.dumps(payload)],
            capture_output=True,
            timeout=CALL_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UsageError(f"executor could not run: {type(exc).__name__}") from exc
    if done.returncode != 0:
        raise UsageError(f"executor call {path} failed with exit {done.returncode}")
    try:
        document = json.loads(done.stdout)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise UnsupportedSchema("executor answer is not JSON") from exc
    execution = document.get("execution") if isinstance(document, dict) else None
    outer = execution.get("value") if isinstance(execution, dict) else None
    if not isinstance(outer, dict) or execution.get("ok") is not True or outer.get("ok") is not True:
        raise UnsupportedSchema("executor answer has no successful value")
    value = outer.get("value")
    if not isinstance(value, dict):
        raise UnsupportedSchema("executor value is not an object")
    return value


def _labels(value: dict) -> tuple[LabelRec, ...]:
    items = value.get("labels")
    if not isinstance(items, list):
        raise UnsupportedSchema("label list has no labels")
    found = []
    for item in items:
        if not isinstance(item, dict) or not _text(item.get("id")) or not _text(item.get("name")):
            raise UnsupportedSchema("a label has no id or name")
        kind = item.get("type") if item.get("type") in ("system", "user") else infer_kind(item["id"])
        found.append(LabelRec(item["id"], item["name"], kind))
    return tuple(found)


def _listed_ids(value: dict) -> list[str]:
    items = value.get("messages", [])
    if not isinstance(items, list) or not set(value) <= {"messages", "nextPageToken", "resultSizeEstimate"}:
        raise UnsupportedSchema("message list is not a Gmail list")
    ids = []
    for item in items:
        if not isinstance(item, dict) or not _text(item.get("id")):
            raise UnsupportedSchema("a listed message has no id")
        ids.append(item["id"])
    return ids


def _message(value: dict, expected_id: str, raw_dir: Path) -> tuple[MessageRec, bytes]:
    message_id, thread_id = value.get("id"), value.get("threadId")
    internal, raw = value.get("internalDate"), value.get("raw")
    labels, history = value.get("labelIds", []), value.get("historyId")
    if message_id != expected_id or not _text(thread_id) or not _text(raw):
        raise UnsupportedSchema("message has no id, threadId or raw")
    if not isinstance(internal, str) or not internal.isdigit():
        raise UnsupportedSchema("message internalDate is not unix milliseconds")
    if not isinstance(labels, list) or not all(_text(label) for label in labels):
        raise UnsupportedSchema("message labelIds is not a list of ids")
    if history is not None and not isinstance(history, str):
        raise UnsupportedSchema("message historyId is not a string")
    try:
        data = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except (binascii.Error, ValueError) as exc:
        raise UnsupportedSchema("message raw is not base64url") from exc
    if len(data) > MAX_MESSAGE_BYTES:
        raise UsageError(f"message {message_id} exceeds the message byte budget")
    received, trusted = chosen_stamp(int(internal) // 1000, None, as_of(None))
    size = value.get("sizeEstimate")
    record = eml_record(
        data,
        gmail_message_id=message_id,
        gmail_thread_id=thread_id,
        label_ids=tuple(labels),
        internal_date=received,
        raw_path=str(raw_dir / (hashlib.sha256(data).hexdigest() + ".eml")),
        size_bytes=size if isinstance(size, int) and not isinstance(size, bool) else None,
        gmail_history_id=history,
        date_trusted=trusted,
    )
    return record, data


def _keep(path: Path, data: bytes) -> None:
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except FileExistsError:
        return
    with os.fdopen(handle, "wb") as out:
        out.write(data)


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)

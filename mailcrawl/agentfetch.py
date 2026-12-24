# SPDX-License-Identifier: MIT
"""Agent-fetch intake through Executor (ADR 0002, ADR 0003).

This is the one module that reaches Executor. It runs `executor call` with read tools only and checks every
answer against the shapes below. Two routes: `rest`, Executor's Google app (Gmail list, get and label-list,
kept as original bytes, refused from 1 February 2027), and `mcp`, Google's Gmail MCP server connected as an
Executor app (search, get and label-list; original bytes when Google gives them, else a structured record).
"""

from __future__ import annotations

import base64
import binascii
import calendar
import hashlib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from mailcrawl import inputio
from mailcrawl.clock import as_of
from mailcrawl.contract import AttachmentRec, LabelRec, MessageRec, infer_kind
from mailcrawl.eml import eml_record
from mailcrawl.extract import PARSER_VERSION
from mailcrawl.inputio import MAX_MESSAGE_BYTES
from mailcrawl.paths import UsageError, ensure_private_directory
from mailcrawl.schema import RECORD_SCHEMA
from mailcrawl.store import UnsupportedSchema
from mailcrawl.textnorm import chosen_stamp, html_to_text

GMAIL = "tools.google.api.gmail.users."
LIST = GMAIL + "gmailUsersMessagesList"
GET = GMAIL + "gmailUsersMessagesGet"
LABELS = GMAIL + "gmailUsersLabelsList"
MAX_RESULTS = 500
CALL_SECONDS = 120
REST_ENDS = calendar.timegm((2027, 2, 1, 0, 0, 0))
REST_PREFIX = "tools.google.api.gmail"

MCP_SEARCH, MCP_THREAD, MCP_GET, MCP_LABELS = "search_threads", "get_thread", "get_message", "list_labels"
PAGE_SIZE = 50
MAX_PAGES = 100
_NAMESPACE = re.compile(r"^tools(?:\.[A-Za-z][A-Za-z0-9_-]{0,63}){1,6}$")

_RECORD_KEYS = frozenset(
    {
        "id", "threadId", "historyId", "internalDate", "sizeEstimate", "labelIds", "sender", "toRecipients",
        "ccRecipients", "bccRecipients", "addressDisplayNames", "subject", "date", "snippet", "plaintextBody",
        "htmlBody", "attachmentIds", "attachments", "viewUrl", "originalMessageId",
    }
)
_SEARCH_KEYS = frozenset({"threads", "nextPageToken", "resultCountEstimate", "omittedContent"})


class _Failed(Exception):
    """Executor ran and the call failed. ``detail`` is the tool's own output, kept out of every message."""

    def __init__(self, path: str, kind: str, detail: str, code: int = 0, *, mcp_text: str = "") -> None:
        super().__init__(path)
        self.path, self.kind, self.detail, self.code = path, kind, detail, code
        self.mcp_text = mcp_text

    def refused(self) -> Exception:
        if self.kind == "exit":
            return UsageError(f"executor call {self.path} failed with exit {self.code}")
        return UnsupportedSchema("executor answer has no successful value")


def fetch(
    executor: str,
    account_id: str,
    max_results: int,
    raw_dir: Path,
    namespace: str | None = None,
) -> tuple[tuple[LabelRec, ...], tuple[MessageRec, ...]]:
    if not 1 <= max_results <= MAX_RESULTS:
        raise UsageError(f"max must be 1 to {MAX_RESULTS}")
    if namespace is None:
        return _fetch_rest(executor, account_id, max_results, raw_dir)
    return _fetch_mcp(executor, account_id, max_results, raw_dir, _checked_namespace(namespace))


def _fetch_rest(executor: str, account_id: str, max_results: int, raw_dir: Path) -> tuple[tuple[LabelRec, ...], tuple[MessageRec, ...]]:
    if as_of(None) >= REST_ENDS:
        raise UsageError(
            "from 1 February 2027 Gmail agent fetch may not read through Executor's Google REST app;"
            " pass --executor-namespace for Google's Gmail MCP server (ADR 0003)"
        )
    labels = _labels(_call(executor, LABELS, {"accountId": account_id, "input": {"path": {"userId": "me"}}}))
    listed = _call(executor, LIST, {"accountId": account_id, "input": {"path": {"userId": "me"}, "query": {"maxResults": max_results}}})
    ids = _listed_ids(listed)
    fetched = []
    for message_id in ids[:max_results]:
        got = _call(executor, GET, {"accountId": account_id, "input": {"path": {"userId": "me", "id": message_id}, "query": {"format": "raw"}}})
        fetched.append(_message(got, message_id, raw_dir))
    return _keep_all(labels, fetched, raw_dir)


def sync_reader(executor: str, account_id: str, namespace: str):
    namespace = _checked_namespace(namespace)
    if not account_id.strip():
        raise UsageError("sync requires an Executor account")
    source = hashlib.sha256(json.dumps([namespace, account_id]).encode()).hexdigest()

    def call(tool: str, arguments: dict) -> dict:
        if tool not in {MCP_SEARCH, MCP_THREAD, MCP_GET, MCP_LABELS}:
            raise UsageError("unsupported Gmail read")
        try:
            result = _invoke(executor, f"{namespace}.{tool}", {"accountId": account_id, "input": arguments})
            value = _mcp_value(result)
        except _Failed as failure:
            if tool == MCP_GET:
                raise
            raise failure.refused() from failure
        if not isinstance(result.get("structuredContent"), dict) or value.get("omittedContent"):
            raise UnsupportedSchema("incomplete Gmail MCP response")
        return value

    return source, call


def _fetch_mcp(executor: str, account_id: str, max_results: int, raw_dir: Path, namespace: str) -> tuple[tuple[LabelRec, ...], tuple[MessageRec, ...]]:
    def call(tool: str, arguments: dict) -> dict:
        return _mcp_value(_invoke(executor, f"{namespace}.{tool}", {"accountId": account_id, "input": arguments}))

    try:
        labels = _mcp_labels(call(MCP_LABELS, {}))
    except _Failed as failed:
        raise failed.refused() from failed
    ids: list[str] = []
    token: str | None = None
    try:
        for _page in range(MAX_PAGES):
            arguments: dict = {"pageSize": PAGE_SIZE, "view": "THREAD_VIEW_IDS_ONLY"}
            if token:
                arguments["pageToken"] = token
            threads, following = _mcp_search(call(MCP_SEARCH, arguments))
            for thread_id in threads:
                found = _mcp_thread_ids(call(MCP_THREAD, {"threadId": thread_id, "messageFormat": "METADATA_ONLY"}), thread_id)
                ids.extend(message_id for message_id in found if message_id not in ids)
                if len(ids) >= max_results:
                    break
            if len(ids) >= max_results or not following or following == token:
                break
            token = following
    except _Failed as failed:
        raise failed.refused() from failed
    fetched = []
    for message_id in ids[:max_results]:
        fetched.append(_mcp_message(call, message_id, raw_dir))
    return _keep_all(labels, fetched, raw_dir)


def _mcp_message(call, message_id: str, raw_dir: Path) -> tuple[MessageRec, bytes | None]:
    try:
        return _message(call(MCP_GET, {"messageId": message_id, "messageFormat": "RAW"}), message_id, raw_dir)
    except _Failed as failed:
        if not _raw_unavailable(failed):
            raise failed.refused() from failed
    try:
        return _record(call(MCP_GET, {"messageId": message_id, "messageFormat": "FULL_CONTENT"}), message_id), None
    except _Failed as failed:
        raise failed.refused() from failed


def _raw_unavailable(failed: _Failed) -> bool:
    if "INVALID_ARGUMENT" in failed.detail.upper().replace(" ", "_"):
        return True
    return failed.mcp_text.startswith("RAW format is not supported for messages with attachments or non-body parts.")


def _mcp_value(value: dict) -> dict:
    """Google's tool output is either the value itself or MCP's `structuredContent` wrapper around it."""
    if value.get("isError") is True:
        text = ""
        match value.get("content"):
            case [{"type": "text", "text": str(message)}]:
                text = message[:4000]
        raise _Failed("mcp", "answer", json.dumps(value)[:4000], mcp_text=text)
    structured = value.get("structuredContent")
    return structured if isinstance(structured, dict) else value


def _checked_namespace(namespace: str) -> str:
    if not _NAMESPACE.match(namespace):
        raise UsageError("executor namespace must look like tools.<app> with safe names")
    if namespace == REST_PREFIX or namespace.startswith(REST_PREFIX + "."):
        raise UsageError("that namespace is Executor's Google REST app, not Google's Gmail MCP server (ADR 0003)")
    return namespace


def _keep_all(
    labels: tuple[LabelRec, ...],
    fetched: list[tuple[MessageRec, bytes | None]],
    raw_dir: Path,
) -> tuple[tuple[LabelRec, ...], tuple[MessageRec, ...]]:
    if any(data is not None for _, data in fetched):
        ensure_private_directory(raw_dir)
    for record, data in fetched:
        if data is not None:
            _keep(Path(str(record.raw_path)), data)
    return labels, tuple(record for record, _ in fetched)


def _invoke(executor: str, path: str, payload: dict) -> dict:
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
        text = (done.stdout + b"\n" + done.stderr).decode("utf-8", errors="replace")[:4000]
        raise _Failed(path, "exit", text, done.returncode)
    try:
        document = json.loads(done.stdout)
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise UnsupportedSchema("executor answer is not JSON") from exc
    execution = document.get("execution") if isinstance(document, dict) else None
    outer = execution.get("value") if isinstance(execution, dict) else None
    if not isinstance(outer, dict) or execution.get("ok") is not True or outer.get("ok") is not True:
        raise _Failed(path, "answer", json.dumps(document)[:4000])
    value = outer.get("value")
    if not isinstance(value, dict):
        raise UnsupportedSchema("executor value is not an object")
    return value


def _call(executor: str, path: str, payload: dict) -> dict:
    try:
        return _invoke(executor, path, payload)
    except _Failed as failed:
        raise failed.refused() from failed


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


def _mcp_labels(value: dict) -> tuple[LabelRec, ...]:
    items = value.get("labels")
    if not isinstance(items, list):
        raise UnsupportedSchema("label list has no labels")
    found = []
    for item in items:
        if not isinstance(item, dict) or not _text(item.get("labelId")) or not _text(item.get("name")):
            raise UnsupportedSchema("a label has no labelId or name")
        kind = {"SYSTEM": "system", "USER": "user"}.get(item.get("labelType"), infer_kind(item["labelId"]))
        found.append(LabelRec(item["labelId"], item["name"], kind))
    return tuple(found)


def _mcp_search(value: dict) -> tuple[list[str], str | None]:
    threads = value.get("threads", [])
    token = value.get("nextPageToken")
    if not isinstance(threads, list) or not set(value) <= _SEARCH_KEYS or not (token is None or isinstance(token, str)):
        raise UnsupportedSchema("thread search is not a Gmail MCP answer")
    ids = []
    for thread in threads:
        if not isinstance(thread, dict) or not _text(thread.get("id")):
            raise UnsupportedSchema("a found thread has no id")
        ids.append(thread["id"])
    return ids, token or None


def _mcp_thread_ids(value: dict, thread_id: str) -> list[str]:
    messages = value.get("messages", [])
    if value.get("id") != thread_id or not isinstance(messages, list):
        raise UnsupportedSchema("thread is not the Gmail MCP thread asked for")
    ids = []
    for message in messages:
        if not isinstance(message, dict) or not _text(message.get("id")):
            raise UnsupportedSchema("a thread message has no id")
        ids.append(message["id"])
    return ids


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


def _record(value: dict, expected_id: str) -> MessageRec:
    """A message Google would not give as raw MIME, as the structured record `mailcrawl.gmail-mcp.v0`."""
    if not set(value) <= _RECORD_KEYS or value.get("id") != expected_id:
        raise UnsupportedSchema("message is not a Gmail MCP FULL_CONTENT message")
    thread_id, internal, history = value.get("threadId"), value.get("internalDate"), value.get("historyId")
    labels, size = value.get("labelIds", []), value.get("sizeEstimate")
    if not _text(thread_id) or not isinstance(internal, str) or not internal.isdigit():
        raise UnsupportedSchema("message has no threadId or an internalDate that is not unix milliseconds")
    if not _strings(labels) or not all(_text(label) for label in labels):
        raise UnsupportedSchema("message labelIds is not a list of ids")
    if not all(_optional_text(value.get(key)) for key in ("sender", "subject", "date", "snippet", "plaintextBody", "htmlBody", "historyId", "viewUrl", "originalMessageId")):
        raise UnsupportedSchema("a message text field is not a string")
    for key in ("toRecipients", "ccRecipients", "bccRecipients", "attachmentIds"):
        if not _strings(value.get(key, [])):
            raise UnsupportedSchema(f"message {key} is not a list of strings")
    if size is not None and (isinstance(size, bool) or not isinstance(size, int)):
        raise UnsupportedSchema("message sizeEstimate is not an integer")
    names = _display_names(value.get("addressDisplayNames", []))
    attachments = _attachment_list(value.get("attachments", []))
    stored = {"schema": RECORD_SCHEMA, **value}
    canonical = json.dumps(stored, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if len(canonical.encode()) > MAX_MESSAGE_BYTES:
        raise UsageError(f"message {expected_id} exceeds the message byte budget")
    received, trusted = chosen_stamp(int(internal) // 1000, None, as_of(None))
    return MessageRec(
        gmail_message_id=expected_id,
        gmail_thread_id=thread_id,
        label_ids=tuple(labels),
        internal_date=received,
        rfc822_message_id=None,
        from_hdr=_address(value.get("sender"), names),
        to_hdr=_addresses(value.get("toRecipients", []), names),
        cc_hdr=_addresses(value.get("ccRecipients", []), names),
        bcc_hdr=_addresses(value.get("bccRecipients", []), names),
        reply_to_hdr=None,
        subject=value.get("subject"),
        snippet=value.get("snippet"),
        gmail_history_id=history,
        body_text=_record_body(value),
        headers=(),
        attachments=attachments,
        raw_json=canonical,
        raw_sha256=hashlib.sha256(canonical.encode()).hexdigest(),
        raw_path=None,
        size_bytes=size,
        in_reply_to=None,
        references_hdr=None,
        auth_results=None,
        date_trusted=trusted,
        raw_form="record",
    )


def _record_body(value: dict) -> str | None:
    plain, html = value.get("plaintextBody"), value.get("htmlBody")
    text = plain if isinstance(plain, str) and plain.strip() else html_to_text(html) if isinstance(html, str) and html.strip() else None
    return None if text is None else text.replace("\r\n", "\n").replace("\r", "\n")[: inputio.MAX_TEXT_CHARS]


def _display_names(items: object) -> dict[str, str]:
    if not isinstance(items, list):
        raise UnsupportedSchema("addressDisplayNames is not a list")
    names = {}
    for item in items:
        if not isinstance(item, dict) or not _text(item.get("emailAddress")) or not _optional_text(item.get("displayName")):
            raise UnsupportedSchema("an addressDisplayName has no emailAddress")
        if item.get("displayName"):
            names[item["emailAddress"].lower()] = item["displayName"]
    return names


def _attachment_list(items: object) -> tuple[AttachmentRec, ...]:
    if not isinstance(items, list):
        raise UnsupportedSchema("attachments is not a list")
    found = []
    for item in items:
        if not isinstance(item, dict) or not all(_optional_text(item.get(key)) for key in ("id", "mimeType", "filename", "partId")):
            raise UnsupportedSchema("an attachment is not Gmail MCP attachment metadata")
        found.append(
            AttachmentRec(
                filename=item.get("filename"),
                mime_type=item.get("mimeType"),
                size_bytes=None,
                attachment_id=item.get("id"),
                extract_status="skipped",
                extract_method="no_bytes",
                ocr_status="not_needed",
                parser_version=PARSER_VERSION,
            )
        )
    return tuple(found)


def _address(address: object, names: dict[str, str]) -> str | None:
    if not isinstance(address, str) or not address:
        return None
    name = names.get(address.lower(), "").replace('"', "'")
    if not name:
        return address
    return f'"{name}" <{address}>' if re.search(r'[,;:<>@()\[\]\\]', name) else f"{name} <{address}>"


def _addresses(items: list[str], names: dict[str, str]) -> str | None:
    return ", ".join(_address(item, names) or item for item in items) or None


def _keep(path: Path, data: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            try:
                os.link(temp, path)
            except FileExistsError:
                if path.is_symlink() or not path.is_file() or path.stat().st_size != len(data) or path.read_bytes() != data:
                    raise UnsupportedSchema("stored message bytes do not match")
        finally:
            temp.unlink(missing_ok=True)


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value)


def _optional_text(value: object) -> bool:
    return value is None or isinstance(value, str)


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)

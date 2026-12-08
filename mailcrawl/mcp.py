# SPDX-License-Identifier: MIT
"""A read-only MCP server over stdio with two tools, search and thread, and nothing else."""

from __future__ import annotations

import json
import sqlite3
from typing import Callable, TextIO

from mailcrawl.configfile import account_email
from mailcrawl.paths import UsageError, canonical_alias, config_path, data_dir
from mailcrawl.review import open_readonly
from mailcrawl.search import search_messages
from mailcrawl.threadread import thread_rows

PROTOCOL = "2025-06-18"
_ACCOUNT = {"type": "string", "description": "Account alias, as given to `mailcrawl init --account`."}
TOOLS = [
    {
        "name": "search",
        "description": "Keyword search over one local mail archive. Read-only.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "account": _ACCOUNT,
                "query": {"type": "string"},
                "k": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10, "description": "most hits returned"},
            },
            "required": ["account", "query"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "thread",
        "description": "One thread as Knowledge gmail-normalize message rows, oldest first. Read-only.",
        "inputSchema": {
            "type": "object",
            "properties": {"account": _ACCOUNT, "id": {"type": "string", "description": "Gmail thread id."}},
            "required": ["account", "id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
]


def serve(stdin: TextIO, stdout: TextIO, *, home: str | None, config: str | None) -> None:
    tools: dict[str, Callable[[dict], dict]] = {
        "search": lambda args: _search(home, args),
        "thread": lambda args: _thread(home, config, args),
    }
    for line in stdin:
        if not line.strip():
            continue
        reply = _handle(line, tools)
        if reply is not None:
            stdout.write(json.dumps(reply, ensure_ascii=False, separators=(",", ":")) + "\n")
            stdout.flush()


def _handle(line: str, tools: dict[str, Callable[[dict], dict]]) -> dict | None:
    try:
        request = json.loads(line)
    except json.JSONDecodeError:
        return _error(None, -32700, "parse error")
    if not isinstance(request, dict):
        return _error(None, -32600, "invalid request")
    ident = request.get("id")
    method = request.get("method")
    params = request.get("params") if isinstance(request.get("params"), dict) else {}
    if ident is None:
        return None
    if method == "initialize":
        return _result(ident, {"protocolVersion": PROTOCOL, "capabilities": {"tools": {}}, "serverInfo": {"name": "mailcrawl", "version": "0"}})
    if method == "ping":
        return _result(ident, {})
    if method == "tools/list":
        return _result(ident, {"tools": TOOLS})
    if method != "tools/call":
        return _error(ident, -32601, "method not found")
    tool = tools.get(str(params.get("name")))
    arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
    if tool is None:
        return _error(ident, -32602, "unknown tool")
    try:
        found = tool(arguments)
    except (UsageError, sqlite3.Error) as exc:
        return _result(ident, {"content": [{"type": "text", "text": str(exc)}], "isError": True})
    return _result(ident, {"content": [{"type": "text", "text": json.dumps(found, ensure_ascii=False)}], "structuredContent": found})


def _search(home: str | None, args: dict) -> dict:
    query = args.get("query")
    k = args.get("k", 10)
    if not isinstance(query, str) or not query.strip():
        raise UsageError("query is required")
    if not isinstance(k, int) or isinstance(k, bool) or not 1 <= k <= 100:
        raise UsageError("k must be 1 to 100")
    conn = _open(home, args)
    try:
        return {"hits": search_messages(conn, query, config={}, k=k)[:k]}
    finally:
        conn.close()


def _thread(home: str | None, config: str | None, args: dict) -> dict:
    thread_id = args.get("id")
    if not isinstance(thread_id, str) or not thread_id:
        raise UsageError("id is required")
    alias = _alias(args)
    owner = account_email(config_path(config), alias)
    conn = _open(home, args)
    try:
        return {"rows": thread_rows(conn, owner, thread_id)}
    finally:
        conn.close()


def _alias(args: dict) -> str:
    account = args.get("account")
    if not isinstance(account, str):
        raise UsageError("account is required")
    return canonical_alias(account)


def _open(home: str | None, args: dict) -> sqlite3.Connection:
    return open_readonly(data_dir(home) / f"{_alias(args)}.db")


def _result(ident: object, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": ident, "result": result}


def _error(ident: object, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": ident, "error": {"code": code, "message": message}}

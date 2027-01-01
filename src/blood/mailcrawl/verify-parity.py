# SPDX-License-Identifier: MIT
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import selectors
import shutil
import sqlite3
import subprocess
import sys
import tempfile

if not os.environ.get("MAILCRAWL_REFERENCE"):
    raise SystemExit("Set MAILCRAWL_REFERENCE to the extracted historical Python source for this comparison")
REPO = Path(os.environ["MAILCRAWL_REFERENCE"]).resolve(strict=True)
if not (REPO / "mailcrawl/cli.py").is_file():
    raise SystemExit("Expected the historical CLI in MAILCRAWL_REFERENCE")
sys.path[:0] = [str(REPO), str(REPO / "tests")]


def parser_cases(parser):
    words = parser.prog.split()[1:]
    yield [*words, "--help"]
    yield ["--json", *words, "-h"]
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            yield words
            yield [*words, "invalid-x"]
            for child in action.choices.values():
                yield from parser_cases(child)
            return
    if any(a.required for a in parser._actions):
        yield words
        yield ["--json", *words]
    account = ["--account", "personal"] if any(a.dest == "account" for a in parser._actions) else []
    for action in parser._actions:
        if action.dest == "help" or action.nargs == 0 or not action.option_strings:
            continue
        flag = action.option_strings[0]
        yield [*words, flag]
        if action.type in (int, float):
            yield ["--json", *words, *account, flag, "wrong"]
        if action.choices:
            yield [*words, *account, flag, "bad"]
    if words and words[0] not in ("init", "mcp") and not any(a.required and a.dest != "account" for a in parser._actions):
        yield [*words, *account, "--invalid-x"]


def invalid_flags():
    for args in (
        ["init"], ["init", "--account", "example"],
        ["init", "--accounts", "team,other", "--email", "user@example.com"],
        ["init", "--account", "../not-allowed", "--email", "user@example.com"],
        ["upgrade", "--list-backups", "--check", "--account", "test"],
        ["stats", "--account", "bad /"], ["stats", "--account", "-"], ["stats", "--account", ""],
        ["import", "mbox", "--account", "personal"], ["--config"], ["--home"],
        ["search", "--account", "personal", "--label", "two"],
        ["thread", "--account", "personal", "--id", "123", "--format", "invalid"],
        ["--json=x", "stats"], ["upgrade", "--account", "personal", "--check=maybe"],
        ["stats", "--account", "team", "--unexpected", "x"],
    ):
        yield args
        yield ["--json", *args]


def thread_fixture(directory):
    from mailcrawl.store import init_account
    from test_thread_read import ThreadReadTest

    path = init_account(directory, "personal", "owner@example.com")
    config = directory / "config.toml"
    config.write_text('[accounts.personal]\nemail="owner@example.com"\n')
    fixture = ThreadReadTest()
    fixture.home = directory
    fixture._upstream_thread()
    with closing(sqlite3.connect(path)) as db, db:
        thread = db.execute(
            "INSERT INTO threads(account_id,gmail_thread_id,msg_count) VALUES (1,'example-2',4)"
        ).lastrowid
        for i in range(4):
            mid = db.execute("""
                INSERT INTO messages(account_id,gmail_message_id,thread_pk,internal_date,
                    from_hdr,to_hdr,cc_hdr,body_text_raw,subject,raw_sha256,provenance_hash,
                    imported_at,door,text_rule,gmail_history_id,reply_to_hdr)
                VALUES(1,?,?,?,'"Áda, Ai" <ADA@example.com>','Bob <bob@example.com>, "Cc, A" <hello@example.com>',
                    'c@example.com',?,'Invitation (UTC): 🚀','d','p',500,?,?,?,'no-reply+team@example.com')
            """, (f"q{i}", thread, 1731865200+i, "Olá!\nOn Wed,\nwrote:\n\n> Que tal?\nSim.\n",
                  "agent-fetch" if i == 0 else "owner-export", i % 2, str(i+100))).lastrowid
            if i == 2:
                db.execute("INSERT INTO message_labels(msg_pk,account_id,gmail_label_id,observed_at) VALUES (?,1,'DRAFT',0)", (mid,))
            db.execute("INSERT INTO headers(msg_pk,name,value) VALUES (?,'list-id','abc')", (mid,))
            db.execute("INSERT INTO attachments(msg_pk,filename,mime_type) VALUES (?,'relatório ❤️.txt',NULL)", (mid,))
    return ["--home", str(directory), "--config", str(config)]


def frames():
    def request(i, method, params=None):
        return json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}})

    def tool(i, name, **args):
        return request(i, "tools/call", {"name": name, "arguments": {"account": "personal", **args}})

    return [
        "", "{", "[]", "42", '{"method":"notifications/initialized"}', request("first", "initialize"),
        request(2, "tools/list"), request(3, "ping"), request("bad", "wrong"), tool(9, "decide"),
        tool(10, "thread", id="missing"), tool(11, "thread", id="18c0ffee0001"),
        tool(12, "thread", id="example-2"), tool(13, "search", query="example"),
        tool(14, "search", query="test", k=True), tool(15, "search", query="test", k=0),
        tool(16, "search", query="  "), tool(17, "thread"),
        tool(18, "search", query="example", account="missing"), request("last", "ping"),
    ]


def check_live(binary, args, env, root):
    with subprocess.Popen([binary, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, env=env, cwd=root) as proc:
        try:
            with selectors.DefaultSelector() as pipe:
                pipe.register(proc.stdout, selectors.EVENT_READ)
                for line in frames()[5:]:
                    proc.stdin.write(line + "\n")
                    proc.stdin.flush()
                    assert pipe.select(5), "MCP stalled with stdin still open"
                    assert json.loads(proc.stdout.readline())["id"] == json.loads(line)["id"]
            proc.stdin.close()
            assert proc.wait(timeout=5) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def verify(root, binary, tool):
    from mailcrawl.cli import _parser

    for directory in ("home", "threads", "tmp"):
        (root / directory).mkdir(mode=0o700)
    env = {"HOME": str(root / "home"), "TMPDIR": str(root / "tmp"), "LANG": "en_US.UTF-8",
           "COLUMNS": "80", "NO_COLOR": "1", "TERM": "dumb", "PYTHONDONTWRITEBYTECODE": "1",
           "PATH": "/nonexistent", "HF_HUB_OFFLINE": "1"}
    oracle = root / "reference.py"
    oracle.write_text(f"import sys\nsys.path.insert(0, {str(REPO)!r})\nfrom mailcrawl.cli import main\nraise SystemExit(main(sys.argv[1:]))\n")
    command = [sys.executable, str(oracle)]

    def invoke(*argv):
        proc = subprocess.run(argv, cwd=root, env=env, capture_output=True, text=True, timeout=180, input="")
        assert proc.returncode == 0, (argv[:3], proc.stderr[:500], proc.stdout[:500])
        return json.loads(proc.stdout)

    def compare(name, cases):
        manifest = root / f"{name}.json"
        manifest.write_text(json.dumps({"kind": "cli", "command": command, "cases": cases}))
        record = invoke(*tool, "app", "record", manifest, name, "--json")
        assert record["status"] == "RECORDED" and record["cases"] == len(cases)
        for step in (["drift", name], ["replay", name, "--binary", binary]):
            result = invoke(*tool, "app", *step, "--json")
            assert result["status"] == "PASS" and result["matched"] == result["total"] == len(cases), result
        print(f"{name}  {len(cases)} recorded, rechecked and replayed", flush=True)

    fixture = root / "takeout.mbox"
    shutil.copyfile(REPO / "testdata/fixtures/mbox/takeout.mbox", fixture)
    base = ["--json", "--home", str(root / "archive"), "--config", str(root / "settings.toml")]
    account = ["--account", "Work-2"]
    invoke(*command, *base, "init", *account, "--email", "owner@example.com")
    assert invoke(*command, *base, "import", "mbox", fixture, *account)["n_new"] == 5
    scope = thread_fixture(root / "threads")
    databases = [root / "threads/personal.db", root / "archive/work-2.db"]

    def digests():
        return [hashlib.sha256(p.read_bytes()).digest() for p in databases]

    before = digests()
    reads = [["upgrade", "--list-backups"], ["upgrade", "--check"], ["threads", "--changed-since", "0"],
             ["stats"], ["takeout", "status"], ["from-me"], ["search", "sample"], ["backfill"]]
    compare("reads", [{"args": base + c + account} for c in reads])
    calls = [["thread", "--format", fmt, "--id", tid]
             for tid in ("18c0ffee0001", "example-2", "missing") for fmt in ("rows", "gmail", "gmail-owner-export")]
    calls += [["threads", "--changed-since", "0"], ["threads", "--changed-since", "-1"],
              ["threads", "--changed-since", "0", "--limit", "0"], ["threads", "--changed-since", "1", "--limit", "1"]]
    compare("conversation", [{"args": ["--json", *scope, *args, "--account", "personal"]} for args in calls])
    mcp = [*scope, "mcp"]
    check_live(binary, mcp, env, root)
    compare("mcp", [{"args": mcp, "stdin": line + "\n"} for line in frames()]
            + [{"args": mcp, "stdin": "\n".join(frames())}])
    assert before == digests(), "read comparison changed a synthetic archive"
    flags = [{"args": args} for args in (*parser_cases(_parser()), *invalid_flags())]
    assert len(flags) == 336, "the Python argument surface changed, review the cases"
    from contextlib import chdir
    from unittest.mock import patch
    with chdir(root), patch.dict(os.environ, env, clear=True):
        verify_syntax(binary, root, env, flags, _parser)


def verify_syntax(binary, root, env, flags, original):
    import contextlib
    import io
    from gmail_cli_contract import gmail_parser
    from mailcrawl.cli import main

    def capture(call, args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                code = call(args)
            except SystemExit as exc:
                code = exc.code
        return code, stdout.getvalue(), stderr.getvalue()

    checked = changed = 0
    contract = gmail_parser(original)
    for case in flags:
        args = case["args"]
        expected = capture(main, args)
        if expected[1].startswith("usage:") or expected[2].startswith("usage:"):
            current = capture(contract.parse_args, args)
            if current != expected:
                assert current[0] == expected[0] and current[0] in (0, 2), args
                changed += 1
                expected = current
        result = subprocess.run([binary, *args], cwd=root, env=env, capture_output=True, text=True, timeout=15)
        assert (result.returncode, result.stdout, result.stderr) == expected, args
        checked += 1
    assert (checked, changed) == (336, 82), (checked, changed)
    print(f"CLI syntax: {checked-changed} historical matches, {changed} revised mail source usage matches", flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without Python optimization to keep the assertions active")
    os.umask(0o077)
    ba = shutil.which("blood-anything")
    assert ba and subprocess.check_output([ba, "--version"], text=True).strip() == "0.3.0"
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="mailcrawl-p10.") as lab:
        verify(Path(lab), Path(sys.argv[1]).resolve(strict=True), [shutil.which("node"), ba])

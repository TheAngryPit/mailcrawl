"""The documented mail sources CLI delta from the frozen Python parser, for syntax checks only."""
import argparse


def gmail_parser(original):
    root = original()
    sub = next(a for a in root._actions if isinstance(a, argparse._SubParsersAction))
    old = list(sub.choices)
    position = old.index("fetch")
    del sub.choices["fetch"], sub.choices["sync"]
    help_rows = sub._choices_actions
    index = next(i for i, row in enumerate(help_rows) if row.dest == "sync")
    help_rows.pop(index)
    login = sub.add_parser("connect", help="authorize a read-only mailbox connection")
    login.add_argument("--account", required=True)
    login.add_argument("--provider",help="google (default), microsoft or imap")
    login.add_argument("--client-file", help="absolute configuration JSON path (optional with a bundled Microsoft client)")
    fetch = sub.add_parser("fetch")
    fetch.add_argument("--account", "--alias", required=True)
    sync = sub.add_parser("sync", help="add new messages from a read-only connection")
    sync.add_argument("--account", required=True)
    for parser in [fetch, sync]:
        parser.add_argument("--provider", help="google (default), executor, or composio" if parser is fetch else "google (default), microsoft, imap, executor or composio")
        parser.add_argument("--composio-account", help="explicit Composio connection ID")
        parser.add_argument("--executor-account")
    fetch.add_argument("--max", type=int, default=50)
    fetch.add_argument("--executor")
    fetch.add_argument("--executor-namespace")
    sync.add_argument("--executor-namespace")
    sync.add_argument("--executor")
    sync.add_argument("--since", type=int, help="first sync only, inclusive Unix seconds")
    sync.add_argument("--until", type=int, help="exclusive Unix seconds, defaults to 20 seconds ago")
    for parser in [fetch, sync]:
        parser.add_argument("--taxonomy")
    old.insert(position, "connect")
    setup = sub.add_parser("setup", help="guide local setup with your own credentials")
    setup.add_argument("--provider", help="google, microsoft, imap, executor or composio")
    setup.add_argument("--email", help="expected mailbox for --verify")
    setup.add_argument("--client-file", help="absolute configuration JSON path (optional with a bundled Microsoft client)")
    setup.add_argument("--verify", action="store_true", help="test identity or folder access without saving a grant")
    old.insert(old.index("import"), "setup")
    discover = sub.add_parser("discover", help="list local mail sources under an explicit root")
    discover.add_argument("--root", required=True)
    old.insert(old.index("import"), "discover")
    imports = sub.choices["import"]._subparsers._group_actions[0]
    for name in ("eml","emlx","maildir","apple-mail","thunderbird"):
        import copy
        child = copy.deepcopy(imports.choices["mbox"])
        child.prog = "mailcrawl import " + name
        imports.choices[name] = child
    search = sub.choices["search"]
    account = search._option_string_actions["--account"]
    account.required = False
    group = search.add_mutually_exclusive_group(required=True)
    group._group_actions.append(account)
    group.add_argument("--all", action="store_true", help="search all accounts in this profile")
    for actions in (search._actions,search._optionals._group_actions):
        actions.insert(actions.index(account)+1, actions.pop())
    ordered = {key:sub.choices[key] for key in old}
    sub.choices.clear()
    sub.choices.update(ordered)
    help_rows.sort(key=lambda row: old.index(row.dest))
    return root

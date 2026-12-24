# SPDX-License-Identifier: MIT
"""CrawlKit control metadata and the selected account’s optional sync binding."""

from __future__ import annotations

import argparse

from mailcrawl import agentfetch, crawlbar_read
from mailcrawl.clock import as_of
from mailcrawl.configfile import account_email, load_config
from mailcrawl.paths import UsageError, config_path, data_dir


def add_commands(sub) -> None:
    actions = sub.add_parser("crawlbar", help="connect one local archive to CrawlBar")
    modes = actions.add_subparsers(dest="action", required=True)
    metadata = sub.add_parser("metadata", help="print CrawlBar control metadata without registering")
    install = modes.add_parser("install", help="register this archive in CrawlBar")
    for p in (metadata, install):
        p.add_argument("--enable-search", action="store_true", help="allow local keyword queries from CrawlBar")
        p.add_argument("--enable-sync", action="store_true", help="enable resume of an existing Gmail MCP sync")
    search = modes.add_parser("search", help="search local keywords without inference")
    search.add_argument("text")
    for p in (metadata, install, search, modes.add_parser("status"), modes.add_parser("doctor"),
              modes.add_parser("refresh", help="resume the configured read-only Gmail MCP sync")):
        p.add_argument("--account", required=True)
        p.add_argument("--json", action="store_true", default=argparse.SUPPRESS)


def binding(home: str | None, config: str | None, alias: str) -> tuple[str, str]:
    profiles = load_config(config_path(config)).get("crawlbar")
    profile = profiles.get(alias) if isinstance(profiles, dict) else None
    if not isinstance(profile, dict):
        raise UsageError("configure the selected account's CrawlBar sync in MailCrawl first")
    account, namespace = profile.get("executor_account"), profile.get("executor_namespace")
    if not isinstance(account, str) or not isinstance(namespace, str):
        raise UsageError("CrawlBar sync needs executor_account and executor_namespace")
    source, _ = agentfetch.sync_reader("executor", account, namespace)
    email = account_email(config_path(config), alias)
    crawlbar_read.status(home, alias, now=as_of(None), required_binding=(email, source))
    return account, namespace


def manifest(home: str | None, config: str | None, alias: str, *, search: bool, sync: bool) -> dict:
    base = ["mailcrawl", "--json", "--home", str(data_dir(home).absolute())]
    scope = ["--account", alias]
    commands = {
        action: {"argv": [*base, "crawlbar", action, *scope], "json": True}
        for action in ("status", "doctor")
    }
    if search:
        commands["search"] = {"argv": [*base, "crawlbar", "search", *scope, "--"], "json": True}
    if sync:
        binding(home, config, alias)
        commands["sync"] = {
            "argv": [*base, "--config", str(config_path(config).absolute()), "crawlbar", "refresh", *scope],
            "json": True, "mutates": True,
        }
    return {
        "schema_version": "crawlkit.control.v1", "id": "mailcrawl", "display_name": "MailCrawl",
        "description": "Mail archive. Status reads local counts. Gmail access is read-only.",
        "binary": {"name": "mailcrawl"}, "paths": {},
        "branding": {"symbol_name": "envelope", "accent_color": "#2678CD"},
        "commands": commands, "capabilities": list(commands), "status_requires_secrets": False,
        "privacy": {"contains_private_messages": True, "exports_secrets": False,
                    "local_only_scopes": ["sqlite"]},
    }

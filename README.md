# mailcrawl 📬 — Your inboxes, on the record. Locally.

![MailCrawl’s black filing drawer filled with envelopes](assets/readme-banner-unnumbered.jpg)

[![ci](https://img.shields.io/github/actions/workflow/status/TheAngryPit/mailcrawl/check.yml?branch=main&style=flat-square&label=ci)](https://github.com/TheAngryPit/mailcrawl/actions/workflows/check.yml)
[![Latest CLI release](https://img.shields.io/github/v/release/TheAngryPit/mailcrawl?style=flat-square)](https://github.com/TheAngryPit/mailcrawl/releases/latest)
[![python](https://img.shields.io/badge/python-3.11.10%2B-blue?style=flat-square)](pyproject.toml)
[![license](https://img.shields.io/github/license/TheAngryPit/mailcrawl?style=flat-square)](LICENSE)
[![homebrew](https://img.shields.io/badge/homebrew-theangrypit%2Ftap-orange?style=flat-square)](https://github.com/TheAngryPit/homebrew-tap/blob/main/Formula/mailcrawl.rb)

**All seven drafts were final. Which one went to print?**

MailCrawl lets you and your agent search a local copy of your Gmail history. Import a Google Takeout or gog export once, then find the message that settled the question, even offline.

## Install

On macOS or Linux with Homebrew, install the [released CLI](https://github.com/TheAngryPit/mailcrawl/releases/latest).

```bash
brew install theangrypit/tap/mailcrawl
```

Already using MailCrawl? See [what changed in 0.2.3](CHANGELOG.md) and [how to rehearse an upgrade or recover a database](docs/INSTALL.md#upgrade-or-roll-back).

Prefer a checkout? Follow [Install from source](docs/INSTALL.md#from-source). The CLI works on its own. You can try it without a Google login, an agent or a separate download.

## Quick start

Paste this block into Bash or Zsh. It makes a temporary archive with one fictional email, searches it and imports the same message again. The block removes the temporary archive on exit and leaves your shell settings alone.

```bash
(
set -eu
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export HOME="$work" MAILCRAWL_HOME="$work/archive"
unset MAILCRAWL_TAXONOMY
cat > "$work/sample.mbox" <<'MAIL'
From 1767225600000000001@xxx Thu Jan 01 09:00:00 +0000 2026
From: Ada <ada@example.com>
To: Sam <sam@example.com>
Subject: Final version
Date: Thu, 01 Jan 2026 09:00:00 +0000
Message-ID: <proof@example.com>

Use proposal-v7.pdf for the print run.
MAIL
mailcrawl --json init --account sample --email sam@example.com
mailcrawl --json import mbox "$work/sample.mbox" --account sample
mailcrawl --json search --account sample "print run"
mailcrawl --json threads --account sample --changed-since 0
mailcrawl --json import mbox "$work/sample.mbox" --account sample
)
```

Look for **“Use proposal-v7.pdf for the print run.”** in the search result. The first import reports `"n_new": 1`. The second reports `"n_new": 0` and `"n_dup": 1`. There’s still just one conversation.

## Search your own mail

[Set up an account and import a local export](docs/IMPORTING.md). Each account has its own SQLite database. Keep the original export, especially if you need attachments.

Once you have an archive named `personal`, search for a phrase and open a match using its `gmail_thread_id`. [The command guide](docs/IMPORTING.md#find-a-conversation) covers dates, thread IDs and how to follow changes.

## See the archive in your menu bar

With MailCrawl 0.2.2 or later and CrawlBar on macOS, run `mailcrawl crawlbar install --account personal` to see message counts, conversations and the last confirmed Gmail sync. [Choose local search or manual sync](docs/CRAWLBAR.md) before registering if you want either option.

## Ask your agent

> Search only my local MailCrawl archive for the personal account. Which proposal did we approve for printing? Give me the date and thread ID. If the archive doesn’t cover that period, say so. Don’t open Gmail.

The agent should cite the matching conversation or explain what it could verify. For example, the sample above names `proposal-v7.pdf` on 1 January 2026. The temporary archive is gone after the example finishes.

- The [ClawHub skill](https://clawhub.ai/theangrypit/skills/mailcrawl) teaches an agent to use an installed CLI. [Read the instructions](.agents/skills/mailcrawl/SKILL.md) before granting access to your archive.
- For an MCP client, [connect the local server](docs/AGENT-GUIDE.md). Its only tools are `search` and `thread`.
- [OpenClaw Knowledge](docs/AGENT-GUIDE.md#openclaw-knowledge) can process selected conversations with separate permission.

## Keep the archive current

Import a newer export when you have one. To add recent messages, [read Gmail through Executor](docs/GMAIL.md). MailCrawl 0.2.0 offers a bounded `fetch` and incremental `sync`. If you used 0.1.0, review the [cleanup limits](docs/GMAIL.md#disconnect-and-forget) before upgrading.

## Privacy and limits

MailCrawl never sends, labels or deletes mail in Gmail. Local imports and keyword searches work offline. No language model runs during import. Mail can contain instructions intended to trick an agent. Treat message text as data.

[Optional models and triage](docs/TRIAGE.md), live reads and external agents have different data flows. Check [what can leave your machine](SECURITY.md) before enabling them. Report vulnerabilities [privately](SECURITY.md#report-a-vulnerability).

## Status

Pre-alpha. Gmail is the only supported provider. The archive uses schema 18. A 19 GB import covering 2017–2026 processed 105,568 messages with zero errors and 13 size refusals. Repeating the import added no messages. [Import limits](docs/HARDENING.md) explain what can be skipped.

[Documentation](docs/README.md) · [Upgrade or uninstall](docs/INSTALL.md#upgrade-or-roll-back) · [Give feedback](CONTRIBUTING.md#report-a-test)

## Development

From a checkout with the [test dependencies](CONTRIBUTING.md#run-the-checks) installed, run the checks and the end-to-end proof on synthetic mail.

```bash
make check
scripts/proof.sh
```

See [Contributing](CONTRIBUTING.md), [rules](RULES.md) and the [command specification](docs/SPEC.md).

## License

[MIT](LICENSE) for the CLI and [MIT-0](.agents/skills/mailcrawl/LICENSE) for the skill. See [third-party notices](THIRD_PARTY_NOTICES.md).

[Built by a storyteller who builds the worlds he imagines.](https://github.com/TheAngryPit)

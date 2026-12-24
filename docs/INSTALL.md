# Install MailCrawl

Pick one installation method. The [quick start](../README.md#quick-start) works from any directory after installation. It includes a fictional email and cleans up its own archive.

## Homebrew

On macOS or Linux with Homebrew, run `brew install theangrypit/tap/mailcrawl`. The [formula](https://github.com/TheAngryPit/homebrew-tap/blob/main/Formula/mailcrawl.rb) installs a source archive from [GitHub Releases](https://github.com/TheAngryPit/mailcrawl/releases). Match its version and SHA-256 to the release. GitHub lists build attestations alongside the release assets.

Run `brew list --versions mailcrawl` to see the installed version. Run `command -v mailcrawl` if you have multiple copies.

## From source

Use Python 3.11.10 or later with SQLite FTS5, pip and venv. The example requires the v0.2.1 tag on [GitHub Releases](https://github.com/TheAngryPit/mailcrawl/releases). For a development checkout you already have, start at the virtual environment step in its root.

```bash
git clone --branch v0.2.1 https://github.com/TheAngryPit/mailcrawl.git
cd mailcrawl
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install .
mailcrawl --help
```

Activate the same environment in each new shell. Run `python3 -m pip show mailcrawl` to check the installed version. To try a different revision, use a separate environment. A checkout can contain commands that the public release lacks.

For PDF text extraction, install Poppler's `pdftotext`. For semantic search and image embeddings, install `python3 -m pip install '.[vectors]'` in the checkout. Optional dependencies and models can require downloads. See [third-party notices](../THIRD_PARTY_NOTICES.md).

## Upgrade or roll back

1. Stop scheduled imports, agents and other archive users. Back up the entire archive directory, including raw files and SQLite sidecars, and the config to private storage. Check for custom paths in your launch commands.
2. With Homebrew, run `brew upgrade theangrypit/tap/mailcrawl`. For source installs, use the chosen tag in a fresh environment. Run the synthetic quick start before opening your data.
3. Test an upgrade on a private copy first. Even `stats` can migrate an older database or fill missing category keys. Use `--home` and `--config` before the command to select the copy.
4. To roll back, reinstall the previous tag in a separate environment and point it at a copy of the matching pre-upgrade backup. Keep the newer archive until you account for any messages added after the backup. An older executable cannot undo a migration.

## Uninstall

Stop schedules and disconnect clients first. If you linked Gmail, follow [disconnect and forget](GMAIL.md#disconnect-and-forget) while the CLI is still available.

Run `brew uninstall mailcrawl` for Homebrew. For a Python installation, activate the environment and run `python3 -m pip uninstall mailcrawl`. These remove the program. Your [archive and config](IMPORTING.md#choose-an-account) are separate, as are exports, backups, agent conversations and Knowledge pages.

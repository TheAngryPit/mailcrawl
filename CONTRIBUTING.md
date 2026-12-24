# Contributing to MailCrawl

## Report a test

Try the [quick start](README.md#quick-start) with the fictional message. For feedback, use [GitHub Issues](https://github.com/TheAngryPit/mailcrawl/issues). Include your CLI version, operating system, installation method and optional agent host. Tell us how long the first search took, which filename it found, what the second import counted and where you got stuck.

For a bug, include the smallest synthetic reproduction, expected behavior and actual outcome. For a feature request, describe the task you want to complete. If an issue already covers your case, add only the new evidence there. Report [security concerns privately](SECURITY.md).

## Fixtures and privacy

Use synthetic fixtures with addresses at `example.com`. Keep real mail, subject lines, account names, addresses, message IDs, local paths, archive files, credentials, age keys and OAuth tokens out of reports, screenshots, commits and pull requests.

## Run the checks

Use a [source checkout](docs/INSTALL.md#from-source) on a branch. Install Make, Bash, Poppler's `pdftotext` and Pillow. Include `sqlite-vec` for the vector checks. Run from the repository root with no mailbox credentials.

```bash
make check
scripts/proof.sh
scripts/wheel-install.sh
```

Open a pull request with the change and its verification. PRs require the `verification` status from hosted CI or the [owner-operated verification route](docs/LOCAL_VERIFICATION.md).

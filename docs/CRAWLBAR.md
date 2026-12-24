# MailCrawl in CrawlBar

Use MailCrawl 0.2.2 or later to register one local archive when CrawlBar already lists MailCrawl. Version 0.2.1 can report status and run diagnostics, but its installer treats a bundled entry as an existing registration. The default installation shows message and conversation counts, checks the local archive and reports the last confirmed Gmail sync. It works offline. Search and manual Gmail reads are separate choices.

## Connect an archive

Install [MailCrawl](INSTALL.md) and [CrawlBar](https://github.com/openclaw/crawlbar) with its CLI. This integration was tested with CrawlBar 0.8.0. [Import an archive](IMPORTING.md) first. Use the same account alias and any custom `--home` and `--config` paths you used for the import. Put those paths before the subcommand.

If your CrawlBar includes MailCrawl, enter the archive alias in **MailCrawl account** in Settings for local status and diagnostics. Choose this route for the default archive location when you only need counts and sync time. For a custom location, search or manual sync, register the archive below before customizing the built-in entry.

Quit CrawlBar before registering. Choose the options below **before** running the install command. To preview the manifest without changing anything, use `mailcrawl metadata --account personal --json` with the same options.

```bash
mailcrawl crawlbar install --account personal
crawlbar status --app mailcrawl --json
open -a CrawlBar
```

Open the menu bar icon and choose MailCrawl. Closing Settings hides the Dock icon. **Refresh status** rereads the local archive. **Sync Now** is available for a configured Gmail connection.

An archive made from an export alone has counts and an unknown sync time. A completed Gmail sync records the end of the last verified interval, even when no messages arrived. The panel marks the archive stale after 30 minutes. Use `crawlbar doctor --app mailcrawl --json` to check the selected local archive and schema. This check does not test OAuth. On removable storage, macOS may require separate permission for CrawlBar to read the archive.

## Optional local search

Add `--enable-search` to the install command to let CrawlBar read up to ten matching messages per query, including subjects, snippets and identifiers. This also makes mail eligible for queries across apps. Treat the results as private. The search uses local keyword indexes and runs no models.

```bash
crawlbar query --app mailcrawl --json -- "meeting agenda"
```

## Optional manual sync

Complete the [first Gmail MCP sync](GMAIL.md#incremental-sync) with a read-only Executor connection. The `executor` executable must be on CrawlBar's PATH. Add this table to your private MailCrawl config, normally `~/.config/mailcrawl/config.toml`. Replace the alias and example identifiers with those used for the first sync. Never put a password or OAuth token here.

```toml
[crawlbar.personal]
executor_account = "example-link"
executor_namespace = "tools.example-gmail"
```

For status, search and manual sync together, use this installation command in place of the first one.

```bash
mailcrawl crawlbar install --account personal --enable-search --enable-sync
```

Use **Sync Now** or `crawlbar refresh --app mailcrawl --json` to resume. This reads Gmail through Executor and writes to the local archive. MailCrawl rejects a different connection and never starts a first sync from CrawlBar. Registration leaves auto-sync and sharing off. Keep a single scheduler if you already have one.

## Existing configurations

The installer writes a private manifest to `~/.crawlbar/apps/mailcrawl.json` and registers the installed executable with CrawlBar. It accepts an untouched default entry only if `crawlbar apps --json` identifies the bundled manifest with `"built_in": true`. It refuses to overwrite an external manifest, a customized entry or a registration of uncertain origin. An existing custom bridge keeps working as configured. If you have one, compare its settings with the metadata preview before deciding whether to switch.

To remove a native registration, quit CrawlBar, move the manifest outside its scanned folders and remove only the `mailcrawl` entry from the `apps` array in a backed-up copy of `~/.crawlbar/config.json`. Save the edited config in place, run `crawlbar config validate` and reopen CrawlBar. The archive and Executor account remain separate. Use the same steps before registering another alias or changing options.

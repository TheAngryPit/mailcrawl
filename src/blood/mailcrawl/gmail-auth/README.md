# Mail connections on macOS

This is a source build feature. The 0.11.0 binary still requires Executor.
Use a private profile on macOS 15+ and run the following with the new build.
Keep the same provider and account for an existing sync cursor.

Use an owner-only file (mode 600) for any supplied client configuration.
The helper uses the macOS login Keychain. Its availability depends on the
login session and Keychain settings. This build makes no device-only guarantee.

## Google (default)

Enable the Gmail API and Gmail MCP service in your own Google Cloud project.
In Google Auth Platform > Clients select **Use this client for an AI-powered agent** for [Gmail MCP](https://developers.google.com/workspace/gmail/api/guides/configure-mcp-server).
Configure consent for the single permission `https://www.googleapis.com/auth/gmail.readonly`.
For a project in testing, add the mailbox as a test user. Download a Desktop
application OAuth client JSON to a private location outside the repository.
Never paste credentials into chat. Do not reuse a Web client.

For a new profile, set BUILD to the absolute bin directory printed by build-native.sh.
Use the real mailbox address in place of owner@example.com. Choose the first
sync interval explicitly. The example uses the previous hour.

```sh
umask 077
profile="$HOME/MailCrawl/example/.mailcrawl-native"
client="$HOME/Private/google-desktop.json"
mkdir -p "$profile/bin" "$profile/home"
install -m 700 "$BUILD/mailcrawl-gmail" "$profile/bin/mailcrawl-gmail"
mc() {
  HOME="$profile/home" CFFIXED_USER_HOME="$profile/home" TMPDIR="$profile/home" \
    "$BUILD/mailcrawl" --json --home "$profile/archive" --config "$profile/settings.toml" "$@"
}
mc init --account example --email owner@example.com
mc connect --account example --client-file "$client"
mc sync --account example --since "$(( $(date +%s) - 3600 ))"
```

Later use `mc sync --account example`. The browser opens only for connect.
The helper uses a loopback callback, state and PKCE. It verifies the returned
scope and primary mailbox before saving a grant in the login Keychain. A verified
access token can be reused for at most five minutes. A locked Keychain or
revoked grant may interrupt a sync. Retry after restoring access. Do not reset
the cursor or switch accounts. Update the private helper along with the binary.

## Optional providers

- Executor keeps the original syntax. Add `--executor-account ACCOUNT_ID --executor-namespace tools.my_gmail_mcp` to sync, using the existing private Executor adapter. Explicit `--provider executor` is also accepted.
- Composio is experimental. Use a dedicated Google connection configured for gmail.readonly only. Confirm its actual scopes before use. The helper restricts operations and checks the mailbox but cannot attest the scope of a pre-existing Composio grant. Use Keychain Access to create a generic password for service `com.mailcrawl.composio`, account equal to the exact connected account ID and password equal to a scoped project API key. Add `--provider composio --composio-account ca_example`. This requires permission for the Composio v3.1 proxy to reach Gmail profile and Google Gmail MCP. No fallback to native Composio tools or another account.
- The first sync still needs `--since`. Add the same provider flags on each resume. The opt-in launchd renderer accepts a profile and alias for Google, the existing connection and namespace pair for Executor, or `--composio-account ca_example`. It expects a private profile installation including bin/mailcrawl. It never schedules a login.
- For CrawlBar refresh after the first sync, set `provider = "google"` in the matching `[crawlbar.example]` table, or set `provider = "composio"` and `composio_account = "ca_example"`. Legacy Executor tables remain valid.

The archive and derived indexes are private local data. Revoking a grant
does not remove local files. Stop the corresponding schedule before revoking
access. Remove the matching Keychain item and review the local retention
procedure. Never run forget without the owner's explicit approval.

## Microsoft and IMAP

Use the same profile and shell function above. Initialize a separate alias for
each mailbox. Use only a configuration file you trust.

- Microsoft Graph uses the MailCrawl public desktop registration by default. To override it, add `--client-file "$HOME/Private/microsoft.json"` to verification and connect. The optional JSON contains `{"client_id":"YOUR_APPLICATION_ID"}`. In a directory where you can [register an application](https://learn.microsoft.com/en-us/entra/identity-platform/quickstart-register-app), allow personal Microsoft accounts for Outlook.com. Under Mobile and desktop applications use `http://localhost/oauth2callback` without a port. Use the Application (client) ID only. The directory owner and the mailbox owner can be different. The helper uses PKCE and asks for delegated Mail.Read, User.Read for identity and offline_access for renewal. The primary mail address must match the configured account.
- IMAP uses TLS on port 993 and a JSON file such as `{"host":"imap.example.com","folder":"INBOX"}`. The username defaults to the account email. If needed, add a `username` field. Create a generic password in Keychain Access with service `com.mailcrawl.imap-password`, the lowercase mailbox address as account and a dedicated app password. Verify the hostname and login yourself before connecting. IMAP cannot attest ownership of an email address. The client uses EXAMINE and BODY.PEEK[], but an app password may allow writes outside MailCrawl. Use Google OAuth for Gmail.
- Keep the same host, folder and username for the IMAP binding. The initial binding is per email in the login Keychain. Use a single folder per email. No automatic folder enumeration.

```sh
mc init --account work --email work@example.com
mc connect --account work --provider microsoft
mc sync --account work --provider microsoft --since "$(( $(date +%s) - 3600 ))"
mc init --account other --email other@example.com
mc connect --account other --provider imap --client-file "$HOME/Private/imap.json"
mc sync --account other --provider imap --since "$(( $(date +%s) - 3600 ))"
```

Repeat sync with the same provider and omit `--since`. The opt-in job renderer
accepts `--provider microsoft` or `--provider imap` after the profile and alias.
Use the CLI for these providers. CrawlBar refresh remains Gmail-specific.
Each interval includes its start and excludes its end. Microsoft uses receipt
time and IMAP uses INTERNALDATE. Late inserts with older dates can be missed.
Use short intervals for initial intake. Each batch allows 100 messages and
128 MiB total, with a 32 MiB limit per MIME file. IMAP checks up to 10,000
candidate UIDs. A refused batch leaves the checkpoint unchanged. Retry with
an earlier exclusive `--until` if the batch was too large. A single oversized
message or too many messages at the same timestamp may require a local export.

## Local archives and search

Discovery only lists candidate paths under the chosen directory. A .mbox
directory is a possible Apple Mail source. An adjacent .msf file suggests
Thunderbird. Neither proves that a complete export exists. Copy MBOX and
Thunderbird files into the private profile with owner-only permissions before
import. For Apple Mail choose complete EMLX files. Detached attachments are
not reconstructed. Maildir reads cur and new, ignoring tmp. Avoid live caches
and symlinks. Split large directories into smaller exports.

```sh
mc discover --root "$profile/exports"
mc import thunderbird "$profile/exports/Inbox" --account work
mc import mbox "$profile/exports/saved.mbox" --account work
mc import apple-mail "$profile/exports/Saved.mbox" --account example
mc import emlx "$profile/exports/1.emlx" --account example
mc import eml "$profile/exports/note.eml" --account example
mc import maildir "$profile/exports/Maildir" --account other
mc search violet --all --k 10
```

Unified keyword search reads up to 64 configured accounts in this profile.
It interleaves each account's top k matches in alias order and returns up to k
groups. The same Message-ID and raw hash are required to group copies. The
`copies` array lists account and archive key among the selected hits. This
does not merge stored records. Missing or incompatible databases fail the
query. Use an account-specific search for semantic ranking.

## Verify a connection without enabling sync

Run `mailcrawl setup` to see the choices. Agents can use `mailcrawl --json setup --provider microsoft` offline. Check `bundled_client` in the Microsoft plan. When true, omit `--client-file` for both `setup --verify` and `connect` to use MailCrawl’s public desktop registration. An explicit file always takes precedence. A failed override stops the login. When false, this build needs your own registration. Google and IMAP still require their own configuration files. If Entra reports AADSTS16000, check the selected directory with the app owner before proceeding. Signing into the portal alone does not verify your mailbox.

Set BUILD to the absolute bin directory of the new build. Use a fresh private profile and the exact primary mailbox address. Keep any optional client file readable only by its owner. Review the provider consent screen before accepting.

```sh
umask 077
profile="$HOME/MailCrawl/check/.mailcrawl-native"
mkdir -p "$profile/bin" "$profile/home"
install -m 700 "$BUILD/mailcrawl-gmail" "$profile/bin/mailcrawl-gmail"
HOME="$profile/home" "$BUILD/mailcrawl" --json setup --provider microsoft \
  --email owner@example.com --verify
```

For Google use `--provider google --client-file "$HOME/Private/google-desktop.json"`. The check requests online access for Google and omits offline_access for Microsoft. It verifies permissions and mailbox identity without saving a grant in Keychain or opening an archive. The provider may record consent. Renewal and sync require separate tests.

For IMAP use `--provider imap` with the host configuration and a previously provisioned app password. EXAMINE checks folder access without reading message bodies or saving a binding.

# 0005. Read-only Microsoft and IMAP sources

Proposed for P0/P1. Supersede the single Executor source boundary in 0002
for explicitly configured Microsoft Graph and IMAP sources. Keep Gmail on
0004. The macOS connection helper owns OAuth and app passwords in Keychain.
The Blood CLI owns the archive, source binding, checkpoints and search.
Only read operations are allowed. Never copy a credential or cursor between
accounts or fall back on another provider. Local file discovery is opt-in
and distinct from importing an owner-selected export. No production changes.

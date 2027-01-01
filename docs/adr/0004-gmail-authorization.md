# 0004. Separate Gmail authorization from Gmail reads

Proposed. Supersedes the Executor requirement in 0002 and 0003 for new profiles.

Default new fetch and sync invocations to a Google desktop grant. Keep explicit
Executor arguments and their cursor identity intact. Select Composio only with a
pinned connection. Both new transports call the Google Gmail MCP endpoint.
Never retry an authorization failure with another account or provider.
Keep each source distinct in the cursor. Require interactive login separately
from scheduled reads. Only the macOS helper handles browser consent and secrets.

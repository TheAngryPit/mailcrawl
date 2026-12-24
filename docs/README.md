# MailCrawl documentation

Start with [one fictional email](../README.md#quick-start). Once you can find the filename in the example, choose how you want to use your own mail.

| I want to… | Read |
| --- | --- |
| Install the released CLI, switch versions or uninstall | [Installation and recovery](INSTALL.md) |
| Search an export I already have | [Takeout, gog and thread search](IMPORTING.md) |
| Ask an agent or prepare conversations for Knowledge | [Agent guide](AGENT-GUIDE.md) |
| Read recent Gmail through Executor or disconnect | [Gmail connection](GMAIL.md) |
| Monitor an archive in the Mac menu bar | [Connect CrawlBar](CRAWLBAR.md) |
| Count and classify messages or enable a model | [Triage and inference](TRIAGE.md) |
| Understand missing content and size limits | [Import and processing limits](HARDENING.md) |
| Report a problem without exposing mail | [Feedback](../CONTRIBUTING.md#report-a-test) · [Private security reports](../SECURITY.md) |

## For contributors

Read the [architecture](../CONTEXT.md), [command contract](SPEC.md) and [rules](../RULES.md). The [project criteria](https://github.com/TheAngryPit/mailcrawl/blob/main/ISA.md) track development. The [verification guide](LOCAL_VERIFICATION.md) describes the checks a pull request needs. The [October audit](READINESS.md) is historical.

The original intake proposal and subsequent decisions explain [why exports and fetched mail differ](adr/0001-two-intake-doors.md), [why Executor holds credentials](adr/0002-executor-as-source-layer.md) and [how Gmail MCP handles missing original bytes](adr/0003-gmail-agent-fetch-through-google-mcp.md).

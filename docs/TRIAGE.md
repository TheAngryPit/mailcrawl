# Triage rules, taxonomy and model calls

How mailcrawl counts and sorts threads, which addresses it treats as yours, and when a command may call a hosted model. [The spec](SPEC.md) is the behavior contract.

## Customize the taxonomy

The default taxonomy is Gmail's own categories. That is the system labels plus `CATEGORY_PERSONAL`, `CATEGORY_SOCIAL`, `CATEGORY_PROMOTIONS`, `CATEGORY_UPDATES`, and `CATEGORY_FORUMS`. Nothing else is inferred. A `pseudo:` label is never a category. Rules that need a content type stay off. `dry-run` says so with `inactive_reason` `gmail_default` and lists rules `2`, `2-read`, `3`, and `4` in `inactive_rules`.

One JSON file customizes this. `--taxonomy` is read first, then `MAILCRAWL_TAXONOMY`, then the config key `taxonomy`, then `~/.config/mailcrawl/taxonomy.json`. `pessoal` means `personal`. A bad file exits 2. A label the account does not have is a warning in `taxonomy_warnings`, and the command still succeeds.

Map a custom label onto a Gmail category:

```json
{"default": {"CATEGORY_PROMOTIONS": ["Example type/Bulletin"]}}
```

Or opt into your own schema. The keys are the schema. This example turns on the content types rules already know:

```json
{
  "default": {
    "newsletter": ["Example type/Bulletin"]
  },
  "thehive": {
    "invoice_receipt": ["Example type/Receipt"]
  }
}
```

`testdata/catalogue/taxonomy.synthetic.json` is that example schema with example label names. It is not the default. Real label names stay in the local file.


## Fill category keys on an existing archive

Use the Python environment where you installed MailCrawl. Replace `personal` with your archive alias. Back up the archive before a migration or backfill.

An archive imported before the Gmail category keys were stored still has the label ids. This fills the missing keys from those ids. It does not reimport, it does not change message rows, and it does not write to Gmail. A second run reports `updated` 0. `stats` and `dry-run` fill the same keys before they count.

```
python3 -m mailcrawl --json backfill --account personal
python3 -m mailcrawl --json stats --account personal
python3 -m mailcrawl --json dry-run --account personal --rules "$(python3 -c 'from mailcrawl.rules import bundled_rules_path; print(bundled_rules_path())')"
```

`stats` uses the rules file shipped in the package. `dry-run` reads `--rules` or `[rules] path` in the config; the command above passes the shipped file. A relative config path is next to the config file. `--rules` stays relative to the working directory.

`stats` and `dry-run` do not write decisions or modify the source export or Gmail. Opening the local archive can migrate its schema, change local file permissions, and backfill missing Gmail category keys. These commands need a writable local archive and do not guarantee byte-for-byte database immutability.

`stats` prints message counts in `by_category` and `uncategorized`, plus `needs_review_rule0` and `needs_review_else`. `dry-run` evaluates the active rules and prints would-be decisions in `by_rule`, `by_state`, and `decisions_by_category`, plus `undecided`.

A `--taxonomy` file matches stored label names. One label may map to several categories, and the thread carries that union. That match wins over a stored `catalogue_key` for the count, and `override_matches` reports messages and threads per category with no label names.

`--export-decisions` writes a local CSV of thread id, rule, lane, override category, and a blank suggestion. `--advise` fills that suggestion for `else` threads only. It does not change the rule, and it is off by default. The bundled advisor is a deterministic stub. `--sample` and `--seed` keep every rule in that file. `*.csv` stays gitignored. The database directory is `--home` or `MAILCRAWL_HOME`, otherwise `~/.local/share/mailcrawl`.

Rule `0` is only `STARRED`. `IMPORTANT` alone falls through. A `SPAM` or `TRASH` thread that reaches it matches rule `spam-trash` and state `resolved`, before reply or action. `else` stays `needs_review` on the decision row, and `dry-run` counts it as `needs_review_else` rather than folding it into rule `0`. `dry-run` does not write decisions. With only the Gmail default, `inactive_reason` stays `gmail_default`.

`rules_version` is `rules-v4`. Phrase lists ship in English and Portuguese. Owner addresses, own domains, `security_senders`, and `test_recipients` live in `~/.config/mailcrawl/config.toml` under the account section. Mail from an owner counts as from me. Mail from a security sender matches rule `4`. A known tester recipient can match rule `test-send`. `testdata/config/owners.synthetic.toml` is the synthetic example. A `config.toml` at the repository root is gitignored.


## Owner addresses

Two account keys in `~/.config/mailcrawl/config.toml` say which mail is yours. `owners` and `domains` match recipients, so mail sent to you counts as mail to self. `owner_addresses` lists your own From addresses. A message from one of them counts as from you when the first `Authentication-Results` block shows Gmail DMARC and a DKIM pass aligned with the From domain. Without `owner_addresses`, only mail with the `SENT` label counts as from you. `from-me` reports the counts and `from-me --apply` stores them. `testdata/config/owners.synthetic.toml` shows both keys.


## Hosted model calls

The default `fake` Jev client and the local embedders stay on this machine. `jev --client http` and `search --jev-client http` post thread text, up to 1 MiB per call, to `https://api.typesafe.ai/v1/systemone`. They refuse to run until the config sets `allow_remote = true` under `[inference.jev]`. They also need `TYPESAFE_API_KEY` or `JEV_API_KEY` and the matching inference point, `jev-battery` or `search-reranker`. A thread over the 1 MiB budget is never sent. It waits for review.

`review run` talks to the model named under `[inference.llm]`. It refuses a remote URL unless that block sets `allow_remote` and the URL is HTTPS.

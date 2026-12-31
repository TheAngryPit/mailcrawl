---
name: verify-mailcrawl
description: Verify the native MailCrawl CLI with a disposable synthetic archive on Apple silicon.
---

Run `make check` from the root, then `cd src/blood/mailcrawl` and run `./build-native.sh` with the pinned compiler and Xcode Metal tools. Require all five native test modes and the final runtime verification. The script prints the absolute binary path. For a previously built binary with matching sources run `./verify-native.sh "$binary"` and `python3 -B verify-isolation.py "$binary"`. Use only disposable profiles, never the installed archive. Run the README example with the installed formula in an isolated prefix before distribution. Report any missing checks.

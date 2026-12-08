.DEFAULT_GOAL := help

.PHONY: help test drives check

VERIFY := .cursor/skills/verify-mailcrawl/bin/mailcrawl-verify
DRIVES := rules-v0 stats-dry-run wheel-rules-jev revive-hold closure-stays-queued time-closure-review owner-alias-from-me

help:
	@printf '%s\n' \
		'Available targets:' \
		'  help   Print available targets (default).' \
		'  test   Run Python unit tests.' \
		'  drives Run the verify drives whose fixtures write raw SQL.' \
		'  check  Run unit tests, those drives and the repo hygiene gate.'

test:
	scripts/config-guard.sh python3 -m unittest discover -s tests -v

drives:
	@export REPO_ROOT="$(CURDIR)" RUN_ID=make-$$$$ EVIDENCE_DIR="$$(mktemp -d)"; \
	rerun="REPO_ROOT='$$REPO_ROOT' RUN_ID='$$RUN_ID' EVIDENCE_DIR='$$EVIDENCE_DIR' '$(CURDIR)/$(VERIFY)'"; \
	$(VERIFY) doctor >"$$EVIDENCE_DIR/make-doctor.out" 2>&1 || { echo "verify doctor failed: evidence in $$EVIDENCE_DIR; rerun $$rerun doctor"; exit 1; }; \
	for f in $(DRIVES); do $(VERIFY) drive --feature $$f >"$$EVIDENCE_DIR/make-$$f.out" 2>&1 || { echo "verify drive $$f failed: evidence in $$EVIDENCE_DIR; rerun $$rerun drive --feature $$f"; exit 1; }; done

check: test drives
	scripts/hygiene.sh

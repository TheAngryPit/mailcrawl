.PHONY: check
check:
	cd src/blood/mailcrawl && blood pkg fetch && blood --frozen pkg fetch --offline
	git diff --exit-code -- src/blood/mailcrawl/package.lock
	src/blood/mailcrawl/ci/portable-native.sh
	python3 -B src/blood/mlx-vlm/test_worker.py
	python3 -B -m unittest discover -s src/blood/mailcrawl/packaging

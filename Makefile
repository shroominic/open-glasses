# Check and package the same sources locally and on GitHub Actions.
PYTHON_DIRS := bridge scripts tests
SWIFT_SOURCES := Package.swift Sources tests/GlassesTests scripts/icon.swift
INTEGRATION_TESTS := tests/test_receiver.py tests/test_relay.py
PYTEST := .venv/bin/python -m pytest -q

# The test and package steps share .venv, .tools and Swift's build directory.
.NOTPARALLEL:
.PHONY: check setup format format-check lint typecheck test test-unit test-integration build smoke

check: format-check lint typecheck test smoke

setup:
	uv lock --check
	uv sync --frozen

format: setup
	.venv/bin/ruff format $(PYTHON_DIRS)
	swift format format --in-place --recursive $(SWIFT_SOURCES)

format-check: setup
	.venv/bin/ruff format --check $(PYTHON_DIRS)
	swift format lint --strict --recursive $(SWIFT_SOURCES)

lint: setup
	.venv/bin/ruff check $(PYTHON_DIRS)
	for script in scripts/*.sh .githooks/pre-commit; do bash -n "$$script" || exit 1; done

typecheck:
	swift build --build-tests

test: test-unit test-integration

test-unit: setup
	swift test
	$(PYTEST) $(addprefix --ignore=,$(INTEGRATION_TESTS))

test-integration: setup
	@command -v ffmpeg >/dev/null || { echo "Install FFmpeg with brew install ffmpeg" >&2; exit 1; }
	./scripts/mediamtx.sh
	OPEN_GLASSES_NGROK_SMOKE=0 $(PYTEST) $(INTEGRATION_TESTS)

build:
	./scripts/build.sh

smoke: build
	.venv/bin/python scripts/smoke.py

# Define the targets
.PHONY: help install dist test test-system test-ci test-browser test-profile test-tmpdir \
        docker-run docker-build docs read-docs clean format gitlint mypy \
        run run-dev run-dash run-dash-dev prepare-version test-version uv-update \
        check-pr-body translations

# Use uv for all program actions
UV := uv
UV_PYTHON := python3
PYTHON := $(UV) run --python $(UV_PYTHON) python
PYTEST := $(UV) run pytest
MYPY := $(UV) run --locked --exact --extra dev python -m mypy --config-file pyproject.toml
PRECOMMIT := $(UV) run --locked --extra dev pre-commit
COMMITIZEN := $(UV) run cz

# In the AI sandbox (ai/compose.yaml sets AI_SANDBOX=1) /tmp is a tmpfs in memory, which pytest's
# temporary files of a full test run fill: there the tests write them to the cache disk unless
# TMPDIR is given, and test-ci empties that folder first, so old runs do not pile up.
AI_TEST_TMPDIR := $(HOME)/.cache/eos-pytest-tmp
ifeq ($(AI_SANDBOX),1)
ifeq ($(origin TMPDIR),undefined)
export TMPDIR := $(AI_TEST_TMPDIR)
endif
endif

# A comma inside the arguments of $(if ...).
COMMA := ,

# - Take VERSION from version.py
# Evaluate only for targets that need it, so typing never runs an unlocked uv command.
VERSION = $(shell $(PYTHON) scripts/get_version.py)

# Default target
all: help

# Target to display help information
help:
	@echo "Available targets:"
	@echo "  format        - Format source code."
	@echo "  gitlint       - Lint last commit message."
	@echo "  mypy          - Run mypy."
	@echo "  install       - Install AEOZ in editable form (development mode) into virtual environment."
	@echo "  update-env    - Update virtual environmenr to match pyproject.toml."
	@echo "  docker-run    - Run entire setup on docker"
	@echo "  docker-build  - Rebuild docker image"
	@echo "  docs          - Generate HTML documentation (in build/docs/html/)."
	@echo "  read-docs     - Read HTML documentation in your browser."
	@echo "  gen-docs      - Generate openapi.json and docs/_generated/*."
	@echo "  clean-docs    - Remove generated documentation."
	@echo "  run           - Run the AEOZ application with AEOZdash in virtual environment."
	@echo "  run-dev       - Run the AEOZ application development server in virtual environment (automatically reloads)."
	@echo "  run-dash      - Run AEOZdash production server in virtual environment."
	@echo "  run-dash-dev  - Run AEOZdash development server in virtual environment (automatically reloads)."
	@echo "  test          - Run tests."
	@echo "  test-finalize - Run all tests (e.g. to finalize a commit)."
	@echo "  test-system   - Run tests with system tests enabled."
	@echo "  test-ci       - Run tests as CI does (server tests, other tests in parallel, browser, docs, Docker)."
	@echo "                  No user config file allowed."
	@echo "  test-browser  - Run the AEOZdash browser tests in headless Chromium (installs Chromium)."
	@echo "  test-profile  - Run tests of the optimization with profiling."
	@echo "  dist          - Create distribution (in dist/)."
	@echo "  clean         - Remove generated documentation, distribution and virtual environment."
	@echo "  prepare-version - Prepare a version defined in setup.py."
	@echo "  translations  - Update the AEOZdash translation template and catalogues from the marked"
	@echo "                  texts (LANGUAGE=<code> also starts the catalogue of a new language)."
	@echo "  check-pr-body - Check .scratch/<branch>/pr.md like the ai-self-review CI job"
	@echo "                  (PR_BRANCH, default: current branch; PR_BASE, default: origin/main;"
	@echo "                  PR_BODY, default: pr.md of this checkout or, in a worktree, the main one)."

# Target to create a version.txt
# Uses pure python write to version.txt to circumvent Windows specific echo handling (which fails).
.PHONY: version-txt
version-txt:
	@$(PYTHON) -c "from pathlib import Path; Path('version.txt').write_text('$(VERSION)', encoding='utf-8')"
	@echo "version.txt set to '$(VERSION)'."

# Target to install AEOZ in editable form (development mode) into virtual environment.
# Upgrades installation and dependencies
install: version-txt
	$(UV) sync --extra dev
	@echo "AEOZ version $(VERSION) installed in editable form (development mode)."

# Target to rebuild the virtual environment.
update-env:
	@echo "Rebuilding virtual environment to match pyproject.toml..."
	$(UV) lock
	$(UV) sync --upgrade --extra dev
	@echo "Environment rebuilt."

# Target to create a distribution.
dist: version-txt
	$(PIP) install build
	$(PYTHON) -m build --wheel
	@echo "Distribution created (see dist/)."

# Target to generate documentation
gen-docs: version-txt
	$(PYTHON) ./scripts/generate_config_md.py --output-file docs/_generated/config.md
	$(PYTHON) ./scripts/generate_openapi_md.py --output-file docs/_generated/openapi.md
	$(PYTHON) ./scripts/generate_openapi.py --output-file openapi.json
	@echo "Documentation generated to openapi.json and docs/_generated."

# Target to update the AEOZdash translation template and catalogues (ADR 0021)
translations:
	$(PYTHON) ./scripts/update_translations.py $(if $(LANGUAGE),--init $(LANGUAGE))

# Target to build HTML documentation
docs: install
	$(PYTEST) --finalize tests/test_docsphinx.py
	@echo "Documentation build to build/docs/html/."

# Target to read the HTML documentation
read-docs:
	@echo "Read the documentation in your browser"
	$(PYTEST) --finalize tests/test_docsphinx.py
	$(PYTHON) -m webbrowser build/docs/html/index.html

# Clean Python bytecode
clean-bytecode:
	find . -type d -name "__pycache__" -exec rm -r {} +
	find . -type f -name "*.pyc" -delete

# Clean target to remove generated documentation and documentation artefacts
clean-docs:
	@echo "Searching and deleting all '_autosummary' directories in docs..."
	@find docs -type d -name '_autosummary' -exec rm -rf {} +;
	@echo "Cleaning docs build directories"
	rm -rf build/docs

# Clean target to remove generated documentation, distribution and virtual environment
clean: clean-docs
	@echo "Cleaning virtual env, distribution and build directories"
	rm -rf build .venv
	@echo "Cleaning uv environment"
	$(UV) clean
	@echo "Deletion complete."

run:
	@echo "Starting AEOZ production server, please wait..."
	$(PYTHON) -m aeoz.applications.aeoz.main --startup_aeozdash true

run-dev:
	@echo "Starting AEOZ development server, please wait..."
	$(PYTHON) -m aeoz.applications.aeoz.main --host localhost --port 8603 --log_level DEBUG --startup_aeozdash false --reload true

run-dash:
	@echo "Starting AEOZdash production server, please wait..."
	$(PYTHON) -m aeoz.applications.aeozdash.main

run-dash-dev:
	@echo "Starting AEOZdash development server, please wait..."
	$(PYTHON) -m aeoz.applications.aeozdash.main --host localhost --port 8604 --aeoz-host localhost --aeoz-port 8603 --log_level DEBUG --reload true

# Target to setup tests.
test-setup: install
	@echo "Setup tests"

# Target to run tests.
test: test-tmpdir
	@echo "Running tests..."
	$(PYTEST) -vs --cov src --cov-report term-missing

# The folder of pytest's temporary files, if the sandbox moved it to the cache disk.
test-tmpdir:
	@if [ "$$TMPDIR" = "$(AI_TEST_TMPDIR)" ]; then mkdir -p "$$TMPDIR"; fi

# Target to run tests as done by CI on Github (.github/workflows/pytest.yml), one part after
# the other: the server tests (test-server), the other tests in parallel (test-shard, without
# splitting them into shards), the browser tests (test-browser) and the Sphinx build (test-checks)
# and the Docker checks (docker-test). Every test runs once. The coverage report covers the first
# two parts, like the test job.
# The parallel part starts TEST_CI_MAX_WORKERS pytest-xdist workers: by default as many as
# scripts/ci_workers.py gives for the CPU and the memory of the machine (at least one per core,
# 3/4 of the hardware threads if more, at most one per 2 GiB), else 8.
TEST_CI_MAX_WORKERS ?= $(or $(shell $(UV) run --frozen python scripts/ci_workers.py 2>/dev/null),8)
test-ci: export COVERAGE_CORE := sysmon
test-ci: test-tmpdir
	@if [ "$$TMPDIR" = "$(AI_TEST_TMPDIR)" ]; then rm -rf "$$TMPDIR" && mkdir -p "$$TMPDIR"; fi
	@echo "Running tests as CI..."
	$(PYTEST) --finalize --check-config-side-effect -m "eos_server and not docs and not docker" -vs --durations=25 --cov src --cov-report= \
		|| { echo "test-ci: FAILED in the server tests"; exit 1; }
	$(PYTEST) --finalize --check-config-side-effect -m "not eos_server and not docs and not docker" -n $(TEST_CI_MAX_WORKERS) -v --durations=25 --cov src --cov-append --cov-report term-missing \
		|| { echo "test-ci: FAILED in the main tests"; exit 1; }
	$(MAKE) --no-print-directory test-browser \
		|| { echo "test-ci: FAILED in the browser tests"; exit 1; }
	$(PYTEST) --finalize --check-config-side-effect -m docs -vs \
		|| { echo "test-ci: FAILED in the docs tests"; exit 1; }
	$(PYTEST) --finalize --check-config-side-effect -m docker -vs \
		|| { echo "test-ci: FAILED in the docker tests"; exit 1; }
	@echo "test-ci: passed"

# Target to check the pull request body an agent wrote to .scratch/<branch>/pr.md, as the
# ai-self-review CI job does, against the local commits PR_BASE..PR_HEAD. PR_HEAD=<branch> checks
# another branch than the checked out one, without a checkout. The script uses only the standard
# library, so it runs without the project environment, like in CI.
PR_HEAD ?= HEAD
PR_BRANCH ?= $(if $(filter-out HEAD,$(PR_HEAD)),$(PR_HEAD),$(shell git branch --show-current))
PR_BASE ?= origin/main
# The checkout that holds .git; a git worktree shares its .scratch/ when it has none of its own.
MAIN_CHECKOUT = $(dir $(shell git rev-parse --path-format=absolute --git-common-dir))
PR_BODY ?= $(firstword $(wildcard .scratch/$(PR_BRANCH)/pr.md \
	$(MAIN_CHECKOUT).scratch/$(PR_BRANCH)/pr.md) .scratch/$(PR_BRANCH)/pr.md)
check-pr-body:
	$(UV_PYTHON) scripts/check_pr_self_review.py --body-file $(PR_BODY) \
		--git-base $(PR_BASE) --git-head $(PR_HEAD)

# Target to run the AEOZdash browser tests in headless Chromium.
# The browser is installed for the user (~/.cache/ms-playwright), not in the virtual environment.
# --extra dev installs playwright even if the environment was synced without it.
test-browser: test-tmpdir
	@echo "Running AEOZdash browser tests..."
	$(UV) run --extra dev playwright install chromium
	$(UV) run --extra dev pytest --browser-test -m browser -vs

# Target to run tests including the system tests.
test-system: test-tmpdir
	@echo "Running tests incl. system tests..."
	$(PYTEST) --system-test -vs --cov src --cov-report term-missing

# Target to run all tests.
test-finalize:
	@echo "Running all tests..."
	$(PYTEST) --finalize

# Target to run tests of the optimization with profiling.
test-profile: test-tmpdir
	@echo "Running tests of the optimization with profiling..."
	$(PYTHON) -m cProfile -s tottime -m pytest -q tests/test_optimizationcompatibility.py

# Target to format code.
format:
	$(PRECOMMIT) run --all-files

# Target to trigger git linting using commitizen for the latest commit messages
gitlint:
	$(COMMITIZEN) check --rev-range main..HEAD

# Check the complete typing policy in the locked development environment.
mypy:
	$(MYPY)

# Run entire setup on docker
docker-run:
	@echo "Build and run AEOZ docker container locally."
	@echo "Persistent data (and config) in ${HOME}/.local/share/AEOZ"
	@docker pull python:3.13.15-slim
	@docker compose up --remove-orphans

docker-build:
	@echo "Build AEOZ docker container locally."
	@echo "Persistent data (and config) in ${HOME}/.local/share/AEOZ"
	@docker pull python:3.13.15-slim
	@docker compose build

# Propagete version info to all version files
# A development version leaves .env, config.yaml and VERSION_DATE at the released version: they
# name the published Docker image, the Home Assistant add-on version and the release date.
prepare-version: install
	$(if $(findstring .dev,$(VERSION)),@echo "Development version $(VERSION): .env$(COMMA) config.yaml and VERSION_DATE keep the released version.",$(PYTHON) ./scripts/update_version.py $(VERSION))
	$(PYTHON) ./scripts/convert_lightweight_tags.py --dry-run
	$(PYTHON) ./scripts/generate_config_md.py --output-file docs/_generated/config.md
	$(PYTHON) ./scripts/generate_openapi_md.py --output-file docs/_generated/openapi.md
	$(PYTHON) ./scripts/generate_openapi.py --output-file openapi.json
	$(PYTEST) -vv --finalize tests/test_doc.py
	$(PRECOMMIT) run --all-files
	@echo "Updated version to $(VERSION) from version.py in config files and doc"

test-version:
	echo "Test version information to be correctly set in all version files"
	$(PYTEST) -vv tests/test_version.py

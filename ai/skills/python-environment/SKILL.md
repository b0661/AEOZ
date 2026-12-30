---
name: python-environment
description: Use before running any Python, uv, pytest, mypy, ruff, pre-commit or make command. Keeps the agent's virtual environment out of the workspace .venv.
---

# Python Environment

## Why

The workspace may be shared with the developer's machine (e.g. a mounted
directory or a container). The workspace `.venv` then belongs to the developer
and is bound to an interpreter on their machine, which does not exist for the
agent. `uv` treats such a `.venv` as broken: it deletes and recreates it for
the agent's interpreter, which breaks the developer's environment, and the
developer's next `uv` call breaks the agent's in turn (e.g. dev tools such as
pytest or mypy go missing).

## Rules

- **Never use, create, modify or delete the workspace `.venv`.**
- Use a virtual environment outside the workspace, selected by
  `UV_PROJECT_ENVIRONMENT`. In the AI development sandbox (`ai/`) it is
  already set for every shell and tool call; check with
  `echo "$UV_PROJECT_ENVIRONMENT"`.
- If it is not set, set it in **every** shell command that runs `uv` or
  `make`, e.g.
  `export UV_PROJECT_ENVIRONMENT="$HOME/.cache/eos-venv" && <command>`.
  Exported variables do not carry over between separate tool calls. Put the
  environment on a disk with enough space (it needs several hundred MB), not
  on a small tmpfs such as `/tmp`.
- It applies to all commands that run Python through `uv`:
  `uv sync`, `uv run ...` (pytest, mypy, python scripts, `pre-commit`), and the
  `make` targets that use `uv run` (`make mypy`, `make gen-docs`, `make test`,
  ...).
- Create or update the environment with the dev tools:

  ```bash
  uv sync --extra dev
  ```

  A plain `uv sync` (without `--extra dev`) removes pytest, mypy and the other
  dev tools from the environment.
- Do not let a newer local `uv` rewrite `uv.lock`: use `uv sync --frozen` /
  `uv run --frozen`. When the lock must change (dependencies changed), lock with
  the `uv` version CI uses (`.github/workflows/pre-commit.yml`), e.g.
  `uv tool run --from uv==<version> uv lock`, and check that `revision` in
  `uv.lock` did not change.
- Do not run commands that remove the workspace `.venv`, e.g. `make clean`
  (`rm -rf build .venv`) or `rm -rf .venv`.
- Run every ad-hoc Python script that imports AEOZ (`uv run python -c ...`,
  a script in the scratchpad) with its own configuration directory:
  `AEOZ_CONFIG_DIR="$(mktemp -d)" uv run --frozen python ...`. Outside pytest
  no fixture redirects the configuration, so creating it (`get_config()`,
  importing `aeoz.applications.aeozdash.main`) writes the user's
  `~/.config/AEOZ/EOS.config.json`, and the next `make test-ci` stops at its
  start until the file is removed.

## Running pytest

- Keep pytest's cache plugin: never pass `-p no:cacheprovider`. The server
  tests (pytest-xprocess) keep their processes in the cache; without it the
  run stops with a usage error. To skip the server tests, deselect them with
  `-m "not eos_server"`.
- Pytest's temporary files go to `TMPDIR`. In the sandbox `/tmp` is a tmpfs in
  memory that a full run fills. The `make` test targets put them into
  `$HOME/.cache/eos-pytest-tmp` there (`test-ci` empties it first); a direct
  `pytest` run needs `TMPDIR="$HOME/.cache/eos-pytest-tmp"` itself.
- `addopts` in `pyproject.toml` sets `--dist loadgroup`: any `pytest -n ...`
  keeps the server tests (marker `eos_server`) on one worker. Another
  `--dist` mode on the command line lets them collide on their fixed ports.
- Limit the pytest-xdist workers of the full test run to the machine (the
  server tests run serially): one per CPU in the AI sandbox (4 CPUs, 10 GiB),
  `make test-ci TEST_CI_MAX_WORKERS=4`; two on a small machine (about 4 GiB
  of memory), `make test-ci TEST_CI_MAX_WORKERS=2`. Run mypy only after
  pytest ended. Run side by side, the out-of-memory killer ends one of them:
  exit code 137 (SIGKILL) without output, not a finding.

## Verify

- `uv run python -c "import sys; print(sys.prefix)"` prints the environment
  outside the workspace, not `<workspace>/.venv`.
- If `uv` reports `Removed virtual environment at: .venv` or
  `Ignoring existing virtual environment linked to non-existent Python
  interpreter`, the variable was not set: the workspace `.venv` was rebuilt.
  Do not try to repair it; tell the developer to run `uv sync --extra dev` on
  their machine.

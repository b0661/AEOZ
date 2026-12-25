#!/usr/bin/env python3
"""Warn about a pull request that changes more than tests and has no changelog fragment.

A change that users, developers or agents notice needs a changelog fragment in ``changelog.d/``,
see ``changelog.d/README.md``. Refactoring and tests alone need none, so the check cannot tell
for sure and only warns. In GitHub Actions the warning is an annotation of the run.

Only the Python standard library is used, so CI needs no project environment::

    python scripts/check_changelog_fragment.py --git-base origin/main

The script returns 1 only if git fails, otherwise 0.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

FRAGMENTS_DIR = "changelog.d/"
FRAGMENTS_README = "changelog.d/README.md"
# Changes that need no fragment on their own.
EXEMPT_PREFIXES = ("tests/", FRAGMENTS_DIR)

WARNING = (
    "This pull request has no changelog fragment. If users, developers or agents notice the "
    "change, add one in changelog.d/, see changelog.d/README.md. Refactoring and tests alone "
    "need none."
)


def needs_fragment(paths: list[str]) -> bool:
    """Check whether changed files call for a fragment that is missing.

    Args:
        paths: The changed files, also the deleted ones.

    Returns:
        True if a file outside ``tests/`` changed and no fragment was added, changed or deleted.
        A release pull request deletes the fragments, so it has none.
    """
    has_fragment = any(
        path.startswith(FRAGMENTS_DIR) and path != FRAGMENTS_README for path in paths
    )
    return not has_fragment and any(not path.startswith(EXEMPT_PREFIXES) for path in paths)


def changed_paths(base: str, cwd: Path | None = None) -> list[str]:
    """Read the files the branch ``HEAD`` changes since its merge base with ``base``.

    Args:
        base: The ref of the base branch, e.g. ``origin/main``.
        cwd: The directory of the repository; the current directory if omitted.

    Returns:
        The paths.

    Raises:
        subprocess.CalledProcessError: If git fails, e.g. for an unknown ref.
    """
    diff = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", f"{base}...HEAD"],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return [line for line in diff.stdout.splitlines() if line]


def main(argv: list[str] | None = None) -> int:
    """Warn if the current branch has no changelog fragment.

    Args:
        argv: The command line arguments; ``sys.argv[1:]`` if omitted.

    Returns:
        The process exit code: 1 if git fails, otherwise 0.
    """
    parser = argparse.ArgumentParser(description="Warn about a missing changelog fragment.")
    parser.add_argument("--git-base", required=True, help="the base branch, e.g. origin/main")
    args = parser.parse_args(argv)
    try:
        paths = changed_paths(args.git_base)
    except subprocess.CalledProcessError as error:
        print(f"error: {' '.join(error.cmd)} failed: {error.stderr.strip()}", file=sys.stderr)
        return 1
    if not needs_fragment(paths):
        print("The changelog fragment is there, or the change needs none.")
    elif os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::warning title=Changelog fragment::{WARNING}")
    else:
        print(f"warning: {WARNING}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

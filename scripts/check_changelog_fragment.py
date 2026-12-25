#!/usr/bin/env python3
"""Warn about a missing changelog fragment and about a fragment name off the branch name.

A change that users, developers or agents notice needs a changelog fragment in ``changelog.d/``,
see ``changelog.d/README.md``. Refactoring and tests alone need none, so the check cannot tell
for sure and only warns. In GitHub Actions the warning is an annotation of the run.

The name of a new fragment starts with the branch name without its type prefix: the branch
``fix/config-startup`` gives ``config-startup.fix.md`` or ``config-startup-log.fix.md``. The sync
records ``*.sync.md`` have fixed names. The branch is ``--branch``, else ``GITHUB_HEAD_REF`` (the
branch of a pull request in GitHub Actions), else the current branch.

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

NAME_WARNING = (
    "The name of the changelog fragment {path} does not start with {prefix}, the branch name "
    "without its type prefix, see changelog.d/README.md."
)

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


def misnamed_fragments(added: list[str], branch: str) -> list[str]:
    """Find new fragments whose name does not start with the branch name.

    Args:
        added: The added files.
        branch: The branch, e.g. ``fix/config-startup``; empty if unknown.

    Returns:
        The paths of the fragments with another name; empty if the branch is unknown.
    """
    prefix = branch.split("/", 1)[-1]
    if not prefix:
        return []
    return [
        path
        for path in added
        if path.startswith(FRAGMENTS_DIR)
        and path != FRAGMENTS_README
        and not path.endswith(".sync.md")
        and not Path(path).name.startswith(prefix)
    ]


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


def added_paths(base: str, cwd: Path | None = None) -> list[str]:
    """Read the files the branch ``HEAD`` adds since its merge base with ``base``.

    Args:
        base: The ref of the base branch, e.g. ``origin/main``.
        cwd: The directory of the repository; the current directory if omitted.

    Returns:
        The paths.

    Raises:
        subprocess.CalledProcessError: If git fails, e.g. for an unknown ref.
    """
    diff = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "--diff-filter=A", f"{base}...HEAD"],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return [line for line in diff.stdout.splitlines() if line]


def current_branch(cwd: Path | None = None) -> str:
    """Give the branch of the pull request in GitHub Actions, else the checked out branch.

    Args:
        cwd: The directory of the repository; the current directory if omitted.

    Returns:
        The branch name; empty if HEAD is detached.
    """
    if os.environ.get("GITHUB_HEAD_REF"):
        return os.environ["GITHUB_HEAD_REF"]
    result = subprocess.run(
        ["git", "branch", "--show-current"],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    return result.stdout.strip()


def _warn(message: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true":
        print(f"::warning title=Changelog fragment::{message}")
    else:
        print(f"warning: {message}")


def main(argv: list[str] | None = None) -> int:
    """Warn about a missing changelog fragment and about fragment names off the branch name.

    Args:
        argv: The command line arguments; ``sys.argv[1:]`` if omitted.

    Returns:
        The process exit code: 1 if git fails, otherwise 0.
    """
    parser = argparse.ArgumentParser(
        description="Warn about a missing changelog fragment and a fragment name off the branch."
    )
    parser.add_argument("--git-base", required=True, help="the base branch, e.g. origin/main")
    parser.add_argument("--branch", help="the branch of the pull request; see the docstring")
    args = parser.parse_args(argv)
    try:
        paths = changed_paths(args.git_base)
        added = added_paths(args.git_base)
    except subprocess.CalledProcessError as error:
        print(f"error: {' '.join(error.cmd)} failed: {error.stderr.strip()}", file=sys.stderr)
        return 1
    branch = args.branch if args.branch is not None else current_branch()
    misnamed = misnamed_fragments(added, branch)
    for path in misnamed:
        _warn(NAME_WARNING.format(path=path, prefix=branch.split("/", 1)[-1]))
    if needs_fragment(paths):
        _warn(WARNING)
    elif not misnamed:
        print("The changelog fragment is there, or the change needs none.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

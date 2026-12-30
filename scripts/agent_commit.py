#!/usr/bin/env python3
"""Commit as an agent: run the checks of the git hooks, then commit without the hooks.

In the AI sandbox the installed git hooks cannot run: they belong to the developer's checkout
on the host, and pre-commit's stash of unstaged changes fails on the read-only ``ai/`` folder.
Agents therefore commit with ``core.hooksPath=/dev/null``. This script runs the checks the
hooks would run, in order, and commits only when all of them pass:

1. stage the given paths, and only those (``git add -- <paths>``);
2. run the pre-commit hooks on the staged files, and on the files of ``HEAD`` with
   ``--amend`` (``pre-commit run --files``, which stashes nothing); when a hook fixed files,
   stage the fixes and run the hooks once more;
3. check the message with ``cz check``, that it carries an ``Assisted-by:`` trailer and that
   a body whose first word is ``Additional`` starts with one of the headings of the
   ``commit-messages`` skill, as written there;
4. ``git -c core.hooksPath=/dev/null commit -F <message> [--amend]``;
5. show what the changelog check of CI says about the branch since ``main``
   (``check_changelog_fragment.py --git-base main``): a missing fragment, or one not named after
   the branch. It only warns, like in CI; the commit stays.

Before step 1 the script checks that the message file exists and that git knows the author and
committer (``user.name`` and ``user.email``, or ``GIT_AUTHOR_*`` and ``GIT_COMMITTER_*``). The
first failing step stops the script; nothing is committed then.

Usage::

    uv run --frozen python scripts/agent_commit.py -F msg.txt [--amend] [--] <path> ...
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

Runner = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]

ASSISTED_BY = re.compile(r"^Assisted-by: \S.*\(\S+\)$", re.MULTILINE)

# The headings of the body of the commit-messages skill
BODY_HEADINGS = ("Additional changes", "Additional fixes", "Additional improvements")


# Commands whose output the script reads instead of showing.
QUERIES = (["git", "diff"], ["git", "diff-tree"], ["git", "var"])

# The base branch for the changelog check after the commit, like the pull requests.
CHANGELOG_BASE = "main"


def run_command(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run a command, show its output unless it is a query, and return the result."""
    result = subprocess.run(
        list(command), capture_output=True, text=True, encoding="utf-8", check=False
    )
    if list(command[:2]) not in QUERIES:
        sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    return result


def _lines(result: subprocess.CompletedProcess[str]) -> list[str]:
    return [line for line in result.stdout.splitlines() if line.strip()]


def precondition_problems(run: Runner, message_file: Path) -> list[str]:
    """Check what the commit needs before anything is staged.

    Args:
        run: Runs a command and returns its result.
        message_file: The file with the commit message.

    Returns:
        The problems found; empty when the commit can start.
    """
    problems: list[str] = []
    if not message_file.is_file():
        problems.append(f"the message file {message_file} does not exist")
    for role in ("AUTHOR", "COMMITTER"):
        if run(["git", "var", f"GIT_{role}_IDENT"]).returncode != 0:
            problems.append(
                f"git does not know the {role.lower()}: set user.name and user.email, or "
                f"GIT_{role}_NAME and GIT_{role}_EMAIL"
            )
    return problems


def files_to_check(run: Runner, amend: bool) -> list[str]:
    """The files the hooks check: the staged ones, with ``--amend`` also those of ``HEAD``.

    Deleted files are left out; the hooks have nothing to check in them.

    Args:
        run: Runs a command and returns its result.
        amend: Whether the commit replaces ``HEAD``.

    Returns:
        The paths, sorted and without duplicates.
    """
    files = set(_lines(run(["git", "diff", "--cached", "--name-only", "--diff-filter=d"])))
    if amend:
        files.update(
            _lines(
                run(
                    [
                        "git",
                        "diff-tree",
                        "--no-commit-id",
                        "--name-only",
                        "-r",
                        "--root",  # a root commit: all its files
                        "--diff-merges=first-parent",  # a merge: against the branch it was on
                        "HEAD",
                    ]
                )
            )
        )
    return sorted(path for path in files if Path(path).exists())


def run_hooks(run: Runner, files: Sequence[str]) -> bool:
    """Run the pre-commit hooks on the files; a second run checks the fixes of the first.

    Args:
        run: Runs a command and returns its result.
        files: The files to check.

    Returns:
        Whether the hooks pass, at the latest after staging their fixes.
    """
    if not files:
        return True
    hooks = [sys.executable, "-m", "pre_commit", "run", "--files", *files]
    if run(hooks).returncode == 0:
        return True
    run(["git", "add", "--", *files])
    return run(hooks).returncode == 0


def check_message(run: Runner, message_file: Path) -> list[str]:
    """Check the commit message.

    Args:
        run: Runs a command and returns its result.
        message_file: The file with the commit message.

    Returns:
        The problems found; empty when the message is fine.
    """
    problems: list[str] = []
    cz = [sys.executable, "-m", "commitizen", "check", "--commit-msg-file", str(message_file)]
    if run(cz).returncode != 0:
        problems.append("commitizen rejects the message")
    text = message_file.read_text(encoding="utf-8")
    if not ASSISTED_BY.search(text):
        problems.append("the message has no 'Assisted-by: <tool> (<model id>)' trailer")
    heading = body_heading_problem(text)
    if heading:
        problems.append(heading)
    return problems


def show_changelog_check(run: Runner) -> None:
    """Show what the changelog check of CI says about the branch since ``CHANGELOG_BASE``.

    Args:
        run: Runs a command and returns its result.
    """
    check = Path(__file__).with_name("check_changelog_fragment.py")
    run([sys.executable, str(check), "--git-base", CHANGELOG_BASE])


def body_heading_problem(text: str) -> str | None:
    """Check the heading of a body that starts with ``Additional``.

    A body whose first word is ``Additional`` starts with one of ``BODY_HEADINGS``, exactly so: no
    colon, no other words. A body that starts otherwise (also ``Additionally, ...``) is not
    checked.

    Args:
        text: The commit message.

    Returns:
        The problem; None when the heading is fine or the body has none.
    """
    body = [line.strip() for line in text.splitlines()[1:] if line.strip()]
    if not body or body[0].split()[0].rstrip(":") != "Additional" or body[0] in BODY_HEADINGS:
        return None
    headings = ", ".join(f"'{heading}'" for heading in BODY_HEADINGS)
    return f"the body heading '{body[0]}' is none of {headings} (commit-messages skill)"


def agent_commit(
    message_file: Path, paths: Sequence[str], amend: bool = False, run: Runner = run_command
) -> int:
    """Stage the paths, run the checks and commit when all pass.

    Args:
        message_file: The file with the commit message.
        paths: The paths to stage; already staged changes are committed as well.
        amend: Whether to replace ``HEAD`` instead of adding a commit.
        run: Runs a command and returns its result.

    Returns:
        0 when committed, 1 when a step failed.
    """
    problems = precondition_problems(run, message_file)
    if problems:
        for problem in problems:
            print(f"agent_commit: {problem}, nothing committed.", file=sys.stderr)
        return 1
    if paths and run(["git", "add", "--", *paths]).returncode != 0:
        print("agent_commit: staging failed, nothing committed.", file=sys.stderr)
        return 1
    files = files_to_check(run, amend)
    if not files and not amend:
        print("agent_commit: nothing staged, nothing committed.", file=sys.stderr)
        return 1
    if not run_hooks(run, files):
        print("agent_commit: the pre-commit hooks fail, nothing committed.", file=sys.stderr)
        return 1
    problems = check_message(run, message_file)
    if problems:
        for problem in problems:
            print(f"agent_commit: {problem}, nothing committed.", file=sys.stderr)
        return 1
    commit = ["git", "-c", "core.hooksPath=/dev/null", "commit", "-q", "-F", str(message_file)]
    if amend:
        commit.append("--amend")
    if run(commit).returncode != 0:
        return 1
    show_changelog_check(run)
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the script from the command line.

    Args:
        argv: Command line arguments; defaults to ``sys.argv[1:]``.

    Returns:
        The exit code: 0 when committed, 1 when a step failed.
    """
    parser = argparse.ArgumentParser(
        description="Run the checks of the git hooks, then commit without the hooks."
    )
    parser.add_argument(
        "-F", "--file", type=Path, required=True, dest="message_file", help="commit message file"
    )
    parser.add_argument("--amend", action="store_true", help="replace HEAD")
    parser.add_argument("paths", nargs="*", help="paths to stage")
    args = parser.parse_args(argv)
    return agent_commit(args.message_file, args.paths, amend=args.amend)


if __name__ == "__main__":
    sys.exit(main())

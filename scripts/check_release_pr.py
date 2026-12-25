#!/usr/bin/env python3
"""Check that a release pull request changes only what a release changes.

A release pull request (title ``chore: prepare release vX.Y.Z``, see
``docs/develop/release.md``) sets the version and moves the changelog fragments into
``CHANGELOG.md``. The check compares the branch with its base and reports:

- a changed file that is not a version file, a generated documentation page or ``CHANGELOG.md``,
  and a changed fragment that is not deleted;
- a fragment left in ``changelog.d/``;
- a development version (``.dev``) in ``VERSION_BASE``;
- a release heading other than ``## <VERSION_BASE> (<date of VERSION_DATE>)`` directly below an
  empty ``## Unreleased``;
- a version that is not higher than the version of the base, except for the final release after
  a release candidate;
- a release with breaking changes whose version does not raise the minor version (major
  version 0) or the major version (from 1.0 on) against the version of the base.

Only the Python standard library is used, so CI needs no project environment::

    python scripts/check_release_pr.py --git-base origin/main

The script returns 1 if it finds a problem or git fails, otherwise 0.
"""

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

VERSION_FILE = "src/aeoz/core/version.py"
VERSION_DATE_FILE = "src/aeoz/core/_version_date.py"
CHANGELOG_FILE = "CHANGELOG.md"
FRAGMENTS_DIR = "changelog.d/"
FRAGMENTS_README = "changelog.d/README.md"
UNRELEASED = "## Unreleased"

# The files make prepare-version changes, and the changelog.
RELEASE_FILES = frozenset(
    {VERSION_FILE, VERSION_DATE_FILE, ".env", "config.yaml", "openapi.json", CHANGELOG_FILE}
)
RELEASE_PREFIXES = ("docs/_generated/",)

# Headings and markers of breaking changes in the changelog, see docs/develop/release.md.
BREAKING_HEADINGS = ("### Breaking changes", "### Read before upgrading")
BREAKING_MARKER = "**Breaking"

_VERSION_BASE = re.compile(r'^VERSION_BASE\s*=\s*"(?P<version>[^"]+)"', re.MULTILINE)
_VERSION_DATE = re.compile(r'^VERSION_DATE\s*=\s*"(?P<date>\d{4}-\d{2}-\d{2})T', re.MULTILINE)
_NUMBERS = re.compile(r"(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)(?P<suffix>.*)")
_PRE_RELEASE = re.compile(r"(?:a|b|rc)\d+")


@dataclass(frozen=True)
class Release:
    """What the check reads from the branch and its base.

    Attributes:
        changes: The changed files as ``(status, path)``, status as of ``git diff --name-status``.
        fragments: The files in ``changelog.d/`` of the branch.
        base_version_py: ``version.py`` of the base.
        version_py: ``version.py`` of the branch.
        version_date_py: ``_version_date.py`` of the branch.
        changelog: ``CHANGELOG.md`` of the branch.
    """

    changes: list[tuple[str, str]]
    fragments: list[str]
    base_version_py: str
    version_py: str
    version_date_py: str
    changelog: str


def _version(text: str) -> str | None:
    match = _VERSION_BASE.search(text)
    return match["version"] if match else None


def change_problems(changes: list[tuple[str, str]], fragments: list[str]) -> list[str]:
    """Check the changed files and the fragments left.

    Args:
        changes: The changed files as ``(status, path)``.
        fragments: The files in ``changelog.d/`` of the branch.

    Returns:
        One message per problem.
    """
    problems = []
    for status, path in changes:
        if path.startswith(FRAGMENTS_DIR) and path != FRAGMENTS_README:
            if status != "D":
                problems.append(f"{path}: a release pull request deletes the fragments only")
        elif path not in RELEASE_FILES and not path.startswith(RELEASE_PREFIXES):
            problems.append(
                f"{path}: a release pull request changes only the version files, the generated "
                f"documentation and {CHANGELOG_FILE}"
            )
    problems.extend(
        f"{path}: the fragment is left; run scripts/changelog_collect.py --release"
        for path in fragments
        if path != FRAGMENTS_README
    )
    return problems


def release_section(changelog: str, heading: str) -> tuple[list[str], list[str]]:
    """Find the section of the release in the changelog.

    Args:
        changelog: The text of the changelog.
        heading: The expected heading of the release.

    Returns:
        The lines of the section without its heading, and one message per problem.
    """
    lines = [line.rstrip() for line in changelog.splitlines()]
    if UNRELEASED not in lines:
        return [], [f"{CHANGELOG_FILE}: there is no {UNRELEASED} heading"]
    following = [
        (index, line)
        for index, line in enumerate(lines)
        if index > lines.index(UNRELEASED) and line
    ]
    if not following or following[0][1] != heading:
        found = following[0][1] if following else "nothing"
        return [], [
            f"{CHANGELOG_FILE}: expected the heading {heading} directly below an empty "
            f"{UNRELEASED}, found {found}"
        ]
    start = following[0][0] + 1
    end = next(
        (index for index in range(start, len(lines)) if lines[index].startswith("## ")),
        len(lines),
    )
    return lines[start:end], []


def is_breaking(section: list[str]) -> bool:
    """Check whether the section of a release has breaking changes.

    Args:
        section: The lines of the section.

    Returns:
        True if it has a breaking heading or an entry marked as breaking.
    """
    return any(line in BREAKING_HEADINGS or BREAKING_MARKER in line for line in section)


def version_problems(version: str, base_version: str, breaking: bool) -> list[str]:
    """Check that the version follows from the changes, see ``docs/develop/release.md``.

    Args:
        version: The version of the release.
        base_version: The version of the base, usually the development version of the last
            release, e.g. ``0.4.1.dev``.
        breaking: Whether the release has breaking changes.

    Returns:
        One message per problem.
    """
    new, old = _NUMBERS.fullmatch(version), _NUMBERS.fullmatch(base_version)
    if new is None or old is None:
        return [f"{VERSION_FILE}: cannot compare the versions {version} and {base_version}"]
    new_numbers = tuple(int(new[part]) for part in ("major", "minor", "patch"))
    old_numbers = tuple(int(old[part]) for part in ("major", "minor", "patch"))
    # The final release after a release candidate keeps its numbers; otherwise the base names a
    # released version (``0.4.1``, or ``0.4.1.dev`` after its release) that the new one exceeds.
    after_candidate = bool(_PRE_RELEASE.match(old["suffix"].lstrip(".")))
    if new_numbers < old_numbers or (new_numbers == old_numbers and not after_candidate):
        return [f"{VERSION_FILE}: the version {version} must be higher than {base_version}"]
    if not breaking or after_candidate:
        return []
    if new_numbers[0] == 0 and new_numbers[:2] == old_numbers[:2]:
        return [
            f"{VERSION_FILE}: the release has breaking changes, so {version} must raise the minor "
            f"version of {base_version} (0.x)"
        ]
    if new_numbers[0] >= 1 and new_numbers[0] == old_numbers[0]:
        return [
            f"{VERSION_FILE}: the release has breaking changes, so {version} must raise the major "
            f"version of {base_version}"
        ]
    return []


def check_release(release: Release) -> list[str]:
    """Check a release pull request.

    Args:
        release: What the check reads from the branch and its base.

    Returns:
        One message per problem; empty if the pull request is a valid release.
    """
    problems = change_problems(release.changes, release.fragments)
    version = _version(release.version_py)
    base_version = _version(release.base_version_py)
    date = _VERSION_DATE.search(release.version_date_py)
    if version is None or base_version is None or date is None:
        missing = f"no VERSION_BASE in {VERSION_FILE} or VERSION_DATE in {VERSION_DATE_FILE}"
        return [*problems, missing]
    if ".dev" in version:
        return [*problems, f"{VERSION_FILE}: {version} is a development version"]
    section, found = release_section(release.changelog, f"## {version} ({date['date']})")
    problems.extend(found)
    if not found:
        problems.extend(version_problems(version, base_version, is_breaking(section)))
    return problems


def read_release(base: str, cwd: Path | None = None) -> Release:
    """Read the branch ``HEAD`` and its merge base with ``base`` from git.

    Args:
        base: The ref of the base branch, e.g. ``origin/main``.
        cwd: The directory of the repository; the current directory if omitted.

    Returns:
        What the check needs.

    Raises:
        subprocess.CalledProcessError: If git fails, e.g. for an unknown ref.
    """

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", check=True
        ).stdout

    merge_base = git("merge-base", base, "HEAD").strip()
    changes = [
        (line.split("\t")[0][0], line.split("\t")[-1])
        for line in git("diff", "--name-status", "--no-renames", merge_base, "HEAD").splitlines()
        if line
    ]
    return Release(
        changes=changes,
        fragments=git("ls-tree", "--name-only", "HEAD", FRAGMENTS_DIR).split(),
        base_version_py=git("show", f"{merge_base}:{VERSION_FILE}"),
        version_py=git("show", f"HEAD:{VERSION_FILE}"),
        version_date_py=git("show", f"HEAD:{VERSION_DATE_FILE}"),
        changelog=git("show", f"HEAD:{CHANGELOG_FILE}"),
    )


def main(argv: list[str] | None = None) -> int:
    """Check the release pull request of the current branch.

    Args:
        argv: The command line arguments; ``sys.argv[1:]`` if omitted.

    Returns:
        The process exit code: 1 if there is a problem or git fails, otherwise 0.
    """
    parser = argparse.ArgumentParser(description="Check a release pull request.")
    parser.add_argument("--git-base", required=True, help="the base branch, e.g. origin/main")
    args = parser.parse_args(argv)
    try:
        problems = check_release(read_release(args.git_base))
    except subprocess.CalledProcessError as error:
        print(f"error: {' '.join(error.cmd)} failed: {error.stderr.strip()}", file=sys.stderr)
        return 1
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    print("The release pull request changes only what a release changes.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

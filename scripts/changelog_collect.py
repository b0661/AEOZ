#!/usr/bin/env python3
"""Collect the changelog fragments into ``CHANGELOG.md``.

A pull request describes its user-visible change in a file of its own in ``changelog.d/``,
see ``changelog.d/README.md``. For a release, this script moves these fragments to the
``## Unreleased`` section of ``CHANGELOG.md`` and deletes the fragment files::

    python scripts/changelog_collect.py

Prepare the changelog of a release: collect the fragments, then put the heading of the release,
``## <VERSION_BASE> (<date of VERSION_DATE>)``, below an empty ``## Unreleased``. The version and
the date come from ``src/aeoz/core/version.py`` and ``src/aeoz/core/_version_date.py``, which
``make prepare-version`` sets::

    python scripts/changelog_collect.py --release

Validate the fragments without changing anything, as the pre-commit hook does::

    python scripts/changelog_collect.py --check

Show the entries without changing anything::

    python scripts/changelog_collect.py --dry-run

The script changes nothing and returns 1 if a fragment is invalid, if the changelog cannot be
read or written, or if the release cannot be prepared. The new changelog replaces the old one in
one step; the fragments are deleted only after that. If a fragment cannot be deleted, the script
returns 1 and names it: its entry is already in the changelog.
"""

import argparse
import contextlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
CHANGELOG_FILE = REPO_ROOT / "CHANGELOG.md"
FRAGMENTS_DIR = REPO_ROOT / "changelog.d"
README_NAME = "README.md"
UNRELEASED = "## Unreleased"
VERSION_FILE = REPO_ROOT / "src" / "aeoz" / "core" / "version.py"
VERSION_DATE_FILE = REPO_ROOT / "src" / "aeoz" / "core" / "_version_date.py"

# As max_filename_length of [tool.eos-filename-linter] in pyproject.toml.
MAX_NAME_LENGTH = 64

# Headings by category, in the order of the subsections in the changelog.
CATEGORIES = {
    "breaking": "Breaking changes",
    "feature": "Features",
    "planning": "Planning and control",
    "forecast": "Forecasts and measurements",
    "adapter": "Adapters",
    "config": "Configuration",
    "api": "REST API and AEOZdash",
    "docker": "Docker",
    "security": "Security",
    "fix": "Fixes",
    "upgrading": "Upgrading",
    # AEOZ: changes that developers and agents notice, and the parent-project sync records.
    "development": "Development",
    "sync": "Parent project sync",
}

_FILE_NAME = re.compile(r"(?P<name>.*)\.(?P<category>[^.]+)\.md", re.DOTALL)
_NAME = re.compile(r"[a-z0-9][a-z0-9._-]*")
_LIST_MARKER = re.compile(r"(?:[-*+]|\d{1,9}[.)])(?:\s|$)")
_HEADING = re.compile(r" {0,3}#{1,6}(?:\s|$)")
_HEADING_UNDERLINE = re.compile(r" {0,3}(?:=+|-+)\s*")
_CODE_FENCE = re.compile(r" {0,3}(?P<fence>`{3,}(?=[^`]*$)|~{3,})")
_VERSION_BASE = re.compile(r'^VERSION_BASE\s*=\s*"(?P<version>[^"]+)"', re.MULTILINE)
_VERSION_DATE = re.compile(r'^VERSION_DATE\s*=\s*"(?P<date>\d{4}-\d{2}-\d{2})T', re.MULTILINE)


class ReleaseError(ValueError):
    """The changelog of a release cannot be prepared."""


@dataclass(frozen=True)
class Fragment:
    """One changelog entry in a file of its own.

    Attributes:
        path: The fragment file.
        category: The key of its category in ``CATEGORIES``.
        text: The Markdown of the entry without list marker and surrounding blank lines.
    """

    path: Path
    category: str
    text: str


def name_problems(file_name: str) -> list[str]:
    """Validate the file name of a fragment.

    Args:
        file_name: The file name without directory.

    Returns:
        One message per problem; empty if the name is valid.
    """
    match = _FILE_NAME.fullmatch(file_name)
    if match is None:
        return ["the file name must be <name>.<category>.md"]
    problems = []
    if not _NAME.fullmatch(match["name"]):
        problems.append(
            "<name> must consist of lowercase letters, digits, '.', '_' and '-' "
            "and start with a letter or digit"
        )
    if match["category"] not in CATEGORIES:
        problems.append(
            f"unknown category '{match['category']}', use one of: {', '.join(CATEGORIES)}"
        )
    if len(file_name) > MAX_NAME_LENGTH:
        problems.append(f"the file name is longer than {MAX_NAME_LENGTH} characters")
    return problems


def has_heading(text: str) -> bool:
    """Check whether a Markdown text has a heading line.

    Args:
        text: The Markdown text. Lines of fenced code blocks are not headings.

    Returns:
        True if there is a heading, with ``#`` or underlined.
    """
    fence = ""
    previous = ""
    for line in text.split("\n"):
        if fence:
            stripped = line.strip()
            if len(stripped) >= len(fence) and not stripped.strip(fence[0]):
                fence = ""
            continue
        match = _CODE_FENCE.match(line)
        if match:
            fence = match["fence"]
            previous = ""
            continue
        if _HEADING.match(line) or (previous.strip() and _HEADING_UNDERLINE.fullmatch(line)):
            return True
        previous = line
    return False


def text_problems(text: str) -> list[str]:
    """Validate the content of a fragment.

    Args:
        text: The Markdown of the entry without surrounding blank lines.

    Returns:
        One message per problem; empty if the content is valid.
    """
    if not text:
        return ["the fragment is empty"]
    problems = []
    if _LIST_MARKER.match(text):
        problems.append(
            "the text must not start with a list marker, the script adds it; use one file per entry"
        )
    if has_heading(text):
        problems.append("the text must not have a heading, the category sets it")
    return problems


def _name_of(file_name: str) -> str:
    """Give the name of a fragment file.

    Args:
        file_name: The file name without directory.

    Returns:
        The file name without category and extension.
    """
    return file_name.rsplit(".", 2)[0]


def load_fragments(directory: Path) -> tuple[list[Fragment], list[str]]:
    """Read and validate all fragments.

    Args:
        directory: The directory with the fragments. Its ``README.md`` and hidden files
            other than Markdown are not fragments. A missing directory has none.

    Returns:
        The valid fragments in the order of their names, the file name without category and
        extension, and one line per problem. A name that is extended follows the shorter one:
        ``config-startup.fix.md`` comes before ``config-startup-log.fix.md``.
    """
    fragments: list[Fragment] = []
    problems: list[str] = []
    if not directory.is_dir():
        return fragments, problems
    for path in sorted(directory.iterdir(), key=lambda entry: (_name_of(entry.name), entry.name)):
        if path.name == README_NAME:
            continue
        # Files of the operating system and of editors, such as .DS_Store.
        if path.name.startswith(".") and path.suffix != ".md":
            continue
        found = name_problems(path.name)
        text = ""
        if not path.is_file():
            found.append("not a file")
        else:
            try:
                # Editors on Windows may add a byte order mark; it must not get into the changelog.
                text = path.read_text(encoding="utf-8-sig").strip()
            except UnicodeDecodeError:
                found.append("the text is not UTF-8")
            else:
                found.extend(text_problems(text))
        if found:
            problems.extend(f"{directory.name}/{path.name}: {problem}" for problem in found)
        else:
            fragments.append(Fragment(path, path.name.split(".")[-2], text))
    return fragments, problems


def format_entry(text: str) -> list[str]:
    """Format the text of a fragment as a list item.

    Args:
        text: The Markdown of the entry without list marker.

    Returns:
        The lines of the list item without line endings.
    """
    first, *further = text.split("\n")
    return [f"- {first}", *(f"  {line}" if line.strip() else "" for line in further)]


def entries_by_heading(fragments: list[Fragment]) -> dict[str, list[str]]:
    """Format the fragments and group them by the heading of their category.

    Args:
        fragments: The fragments in the order in which they are added.

    Returns:
        The lines of the entries by heading, in the order of ``CATEGORIES``.
    """
    result: dict[str, list[str]] = {}
    for category, title in CATEGORIES.items():
        lines = [
            line
            for fragment in fragments
            if fragment.category == category
            for line in format_entry(fragment.text)
        ]
        if lines:
            result[f"### {title}"] = lines
    return result


def _find(lines: list[str], prefix: str, start: int, end: int) -> int:
    """Find the first line that starts with a prefix.

    Args:
        lines: The lines to search.
        prefix: The start of the line.
        start: The index of the first line to search.
        end: The index after the last line to search.

    Returns:
        The index of the line, or ``end`` if there is none.
    """
    return next((index for index in range(start, end) if lines[index].startswith(prefix)), end)


def _insert(lines: list[str], index: int, block: list[str]) -> None:
    """Insert lines after the last line with text before an index.

    The blank lines before the index then separate the block from what follows.

    Args:
        lines: The lines to change.
        index: The index of the heading that follows the block, or the number of lines.
        block: The lines to insert.
    """
    while index > 0 and not lines[index - 1].strip():
        index -= 1
    if index < len(lines) and lines[index].strip():
        block = [*block, ""]
    lines[index:index] = block


def add_entries(changelog: str, entries: dict[str, list[str]]) -> str:
    """Add entries to the ``## Unreleased`` section of a changelog.

    Args:
        changelog: The text of the changelog with ``\\n`` line endings.
        entries: The lines of the entries by heading, see ``entries_by_heading``.

    Returns:
        The new text. All existing lines are unchanged.
    """
    if not entries:
        return changelog
    lines = changelog.removesuffix("\n").split("\n")
    order = [f"### {title}" for title in CATEGORIES.values()]

    if UNRELEASED not in map(str.rstrip, lines):
        _insert(lines, _find(lines, "## ", 0, len(lines)), ["", UNRELEASED])
    start = [line.rstrip() for line in lines].index(UNRELEASED) + 1

    for heading, entry_lines in entries.items():
        end = _find(lines, "## ", start, len(lines))
        headings = {
            lines[index].rstrip(): index
            for index in reversed(range(start, end))
            if lines[index].startswith("### ")
        }
        if heading in headings:
            first = headings[heading] + 1
            index = _find(lines, "### ", first, end)
            is_empty = not any(line.strip() for line in lines[first:index])
            _insert(lines, index, ["", *entry_lines] if is_empty else entry_lines)
        else:
            later = order[order.index(heading) + 1 :]
            index = min((headings[name] for name in later if name in headings), default=end)
            _insert(lines, index, ["", heading, "", *entry_lines])
    return "\n".join(lines) + "\n"


def release_heading(version_file: Path, version_date_file: Path) -> str:
    """Give the changelog heading of the release that ``make prepare-version`` prepared.

    Args:
        version_file: The module with ``VERSION_BASE``.
        version_date_file: The module with ``VERSION_DATE``, a UTC date-time.

    Returns:
        The heading, e.g. ``## 0.4.1 (2026-12-25)``.

    Raises:
        ReleaseError: If a value is missing or the version is a development version.
        OSError: If a file cannot be read.
    """
    version = _VERSION_BASE.search(version_file.read_text(encoding="utf-8"))
    date = _VERSION_DATE.search(version_date_file.read_text(encoding="utf-8"))
    if version is None or date is None:
        raise ReleaseError(
            f"no VERSION_BASE in {version_file.name} or no VERSION_DATE in "
            f"{version_date_file.name}"
        )
    if ".dev" in version["version"]:
        raise ReleaseError(
            f"VERSION_BASE is the development version {version['version']}: set the version of "
            "the release and run make prepare-version first"
        )
    return f"## {version['version']} ({date['date']})"


def add_release_heading(changelog: str, heading: str) -> str:
    """Put the heading of a release below the ``## Unreleased`` heading.

    The entries of ``## Unreleased`` then belong to the release, and ``## Unreleased`` stays as
    an empty section for the next one.

    Args:
        changelog: The text of the changelog with ``\\n`` line endings.
        heading: The heading of the release, see ``release_heading``.

    Returns:
        The new text.

    Raises:
        ReleaseError: If the release already has a heading, or there is nothing to release.
    """
    lines = changelog.removesuffix("\n").split("\n")
    version_heading = heading.split(" (")[0]
    if any(
        line.rstrip() == version_heading or line.startswith(f"{version_heading} (")
        for line in lines
    ):
        raise ReleaseError(f"the changelog already has the heading {version_heading}")
    stripped = [line.rstrip() for line in lines]
    start = stripped.index(UNRELEASED) + 1 if UNRELEASED in stripped else len(lines)
    end = _find(lines, "## ", start, len(lines))
    if not any(line.strip() for line in lines[start:end]):
        raise ReleaseError(
            f"nothing to release: no changelog fragments and no entries below {UNRELEASED}"
        )
    lines[start:start] = ["", heading]
    return "\n".join(lines) + "\n"


def write_atomically(path: Path, data: bytes) -> None:
    """Replace the content of a file in one step.

    The data goes to a temporary file next to it first, which then replaces the file. If that
    fails, the file is unchanged.

    Args:
        path: The file.
        data: The new content.

    Raises:
        OSError: If the file cannot be written.
    """
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        temporary.write_bytes(data)
        temporary.replace(path)
    except OSError:
        with contextlib.suppress(OSError):
            temporary.unlink(missing_ok=True)
        raise


def collect(
    changelog_file: Path, fragments: list[Fragment], release: str | None = None
) -> list[str]:
    """Move fragments into the changelog and delete their files.

    Args:
        changelog_file: The changelog. Its line endings are kept.
        fragments: The valid fragments.
        release: The heading of a release to put below ``## Unreleased``; ``None`` for none.

    Returns:
        One line per fragment that could not be deleted; its entry is in the changelog.

    Raises:
        ReleaseError: If the release cannot be prepared. Nothing is changed then.
        OSError: If the changelog cannot be read or written. Nothing is changed then.
    """
    # Bytes, because the text mode would change the line endings of the whole file.
    text = changelog_file.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    text = add_entries(text.replace("\r\n", "\n"), entries_by_heading(fragments))
    if release is not None:
        text = add_release_heading(text, release)
    write_atomically(changelog_file, text.replace("\n", newline).encode("utf-8"))
    left: list[str] = []
    for fragment in fragments:
        try:
            fragment.path.unlink()
        except OSError as error:
            left.append(f"{FRAGMENTS_DIR.name}/{fragment.path.name}: {error}")
    return left


def main(argv: list[str] | None = None) -> int:
    """Collect, validate or show the changelog fragments.

    Args:
        argv: The command line arguments; ``sys.argv[1:]`` if omitted.

    Returns:
        The process exit code: 1 if a fragment is invalid, a file cannot be read or written, or
        the release cannot be prepared, otherwise 0.
    """
    parser = argparse.ArgumentParser(
        description="Move the changelog fragments of changelog.d/ into CHANGELOG.md."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check", action="store_true", help="validate the fragments and change nothing"
    )
    mode.add_argument(
        "--dry-run", action="store_true", help="print the entries by heading and change nothing"
    )
    mode.add_argument(
        "--release",
        action="store_true",
        help="collect, then put the heading of the version of version.py below ## Unreleased",
    )
    args = parser.parse_args(argv)

    try:
        fragments, problems = load_fragments(FRAGMENTS_DIR)
    except OSError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    if args.check:
        return 0
    if not fragments and not args.release:
        print("There are no changelog fragments.")
        return 0
    if args.dry_run:
        sections = entries_by_heading(fragments).items()
        print("\n\n".join("\n".join([heading, "", *lines]) for heading, lines in sections))
        return 0
    try:
        release = release_heading(VERSION_FILE, VERSION_DATE_FILE) if args.release else None
        left = collect(CHANGELOG_FILE, fragments, release)
    except (OSError, ReleaseError) as error:
        print(f"error: {error}\nNothing was changed.", file=sys.stderr)
        return 1
    if left:
        print(
            f"error: the entries are in {CHANGELOG_FILE.name}, but these fragments could not be "
            "deleted. Delete them by hand; running the script again would add their entries "
            "again:\n" + "\n".join(left),
            file=sys.stderr,
        )
        return 1
    print(f"Moved {len(fragments)} changelog fragments to {CHANGELOG_FILE}.")
    if release is not None:
        print(f"Added the heading {release}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

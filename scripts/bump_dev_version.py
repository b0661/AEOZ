#!/usr/bin/env python3
"""Update VERSION_BASE in version.py after a release tag.

Behavior:
- Read VERSION_BASE from version.py
- Advance to the next patch or release candidate and append ".dev" once
- Write back the updated file
- Write the new version into the generated OpenAPI description (openapi.json and
  docs/_generated/openapi.md) as ``v<version>``, e.g. ``v0.2.0.dev``. The pull request of the dev
  version is then complete without the project environment; tests/test_doc.py ignores the digits
  that the generator adds after ``.dev``.

The other files of ``make prepare-version`` keep the released version on purpose: ``.env`` holds
the tag of the published Docker image, ``config.yaml`` the version of the Home Assistant add-on,
and ``src/aeoz/core/_version_date.py`` the release date (a dev version takes its date digits from
git, and from this file where git is not used, e.g. in GitHub Actions).
``docs/_generated/config.md`` holds no version.

Usage::

    python scripts/bump_dev_version.py                       # the files of the repository
    python scripts/bump_dev_version.py version.py [openapi.json openapi.md ...]

This ensures:
    0.2.0        --> 0.2.1.dev
    0.2.0.dev    --> 0.2.0.dev
    0.2.0rc1     --> 0.2.0rc2.dev
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "src" / "aeoz" / "core" / "version.py"
OPENAPI_FILES = [ROOT / "openapi.json", ROOT / "docs" / "_generated" / "openapi.md"]

# The version of the description: info.version, the first "version" with a string value in
# openapi.json, and the version line of the Markdown page.
OPENAPI_VERSION_PATTERNS = {
    ".json": re.compile(r'("version":\s*")v[^"]*(")'),
    ".md": re.compile(r"(?m)^(\*\*Version\*\*: `)[^`]*(`)$"),
}


def next_dev_version(version: str) -> str:
    """Return the development version that follows a version.

    Args:
        version: Release ``x.y.z``, release candidate ``x.y.zrcN`` or development version.

    Returns:
        The next patch version or release candidate with the suffix ``.dev``. A development
        version is returned unchanged.

    Raises:
        ValueError: If the version has none of these forms.
    """
    m = re.fullmatch(r"(\d+\.\d+\.(?:\d+rc)?)(\d+)(\.dev)?", version)
    if not m:
        raise ValueError(f"Invalid version: {version}")
    prefix, number, dev = m.groups()
    if dev:
        return version
    return f"{prefix}{int(number) + 1}.dev"


def bump_dev_version_file(file: Path) -> str:
    text = file.read_text(encoding="utf-8")

    # Extract current version
    m = re.search(r'^VERSION_BASE\s*=\s*["\']([^"\']+)["\']', text, flags=re.MULTILINE)
    if not m:
        raise ValueError("VERSION_BASE not found")

    new_version = next_dev_version(m.group(1))

    # Replace inside file content
    new_text = re.sub(
        r'^VERSION_BASE\s*=\s*["\']([^"\']+)["\']',
        f'VERSION_BASE = "{new_version}"',
        text,
        flags=re.MULTILINE,
    )

    file.write_text(new_text, encoding="utf-8")

    return new_version


def update_openapi_version(file: Path, version: str) -> None:
    """Write the version into a generated OpenAPI description.

    Args:
        file: openapi.json or the generated Markdown page.
        version: The version without the leading ``v``.

    Raises:
        ValueError: If the file type is unknown or the file has no version.
    """
    pattern = OPENAPI_VERSION_PATTERNS.get(file.suffix)
    if pattern is None:
        raise ValueError(f"{file.name}: no OpenAPI description (.json or .md)")
    text = file.read_text(encoding="utf-8")
    new_text, count = pattern.subn(lambda m: f"{m[1]}v{version}{m[2]}", text, count=1)
    if count == 0:
        raise ValueError(f"{file.name}: no version found")
    file.write_text(new_text, encoding="utf-8")


def main():
    # Use CLI arguments or fall back to the files of the repository.
    version_file = Path(sys.argv[1]) if len(sys.argv) > 1 else VERSION_FILE
    openapi_files = [Path(arg) for arg in sys.argv[2:]] if len(sys.argv) > 1 else OPENAPI_FILES

    try:
        new_version = bump_dev_version_file(version_file)
        for openapi_file in openapi_files:
            update_openapi_version(openapi_file, new_version)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    # MUST print to stdout
    print(new_version)


if __name__ == "__main__":
    main()

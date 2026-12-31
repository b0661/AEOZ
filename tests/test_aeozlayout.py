"""Layout test: the names and paths where AEOZ differs from its parent project.

AEOZ renamed the package, documentation path, environment variables, default directories,
distribution, container image, documentation host and User-Agent of its parent project
Akkudoktor-EOS. The "AEOZ layout" table of ``ai/skills/parent-project-port/SKILL.md`` maps them;
this test enforces every row but the issue references (``Akkudoktor-EOS/EOS#<n>``), which only
the review of a port can tell from AEOZ references. Ports from the parent project bring the old
names back; these tests catch them in the tracked files. A changed row of the table changes this
test in the same commit.
"""

import io
import re
import subprocess
import tokenize
from pathlib import Path

import pytest

DIR_PROJECT_ROOT = Path(__file__).parent.parent

# Files that name the parent project's layout on purpose: release history, the mapping tables
# for ports and backports, the port script and this test.
OLD_NAMES_ALLOWED = {
    "CHANGELOG.md",
    "ai/skills/backport-to-parent/CONTROL.md",
    "ai/skills/backport-to-parent/SKILL.md",
    "ai/skills/parent-project-port/SKILL.md",
    "scripts/audit_port_diff.py",
    "scripts/port_parent_patch.py",
    "tests/test_aeozlayout.py",
    # Names the variables of the parent project to test the warning about them.
    "tests/test_configenvironment.py",
    # Ports parent-project commits made in the parent's layout.
    "tests/test_portparentpatch.py",
}

# Names of the parent project's layout that AEOZ replaced: name -> (text every match contains,
# in lowercase, to skip files cheaply; pattern).
OLD_NAMES: dict[str, tuple[str, re.Pattern[str]]] = {
    "package akkudoktoreos": ("akkudoktoreos", re.compile(r"akkudoktoreos")),
    "default directory net.akkudoktor.eos": (
        "net.akkudoktor.eos",
        re.compile(r"net\.akkudoktor\.eos"),
    ),
    "default directory author APP_AUTHOR": ("app_author", re.compile(r"\bAPP_AUTHOR\b")),
    "distribution or docs host akkudoktor-eos": (
        "akkudoktor-eos",
        re.compile(r"akkudoktor-eos"),
    ),
    "image akkudoktor/eos": ("akkudoktor/", re.compile(r"(?<![\w-])akkudoktor/(?:eos|aeoz)\b")),
    # The former repository and its images, in any case.
    "repository or image b0661/eos": ("b0661/eos", re.compile(r"(?i)b0661/eos\b")),
    # An environment variable with the parent project's prefix; AEOZ_ does not match.
    "environment prefix EOS_": (
        "eos_",
        re.compile(r"(?<![A-Za-z0-9_])EOS_[A-Z][A-Z0-9_]*(?![a-z])"),
    ),
    # A client name sent to external services; issue references Akkudoktor-EOS/EOS#<n> stay.
    "User-Agent Akkudoktor-EOS/": ("akkudoktor-eos/", re.compile(r"Akkudoktor-EOS/(?!EOS\b)")),
}

# Text that must be present: (path, pattern) per row of the AEOZ layout table.
AEOZ_SETTINGS: list[tuple[str, str]] = [
    ("pyproject.toml", r'(?m)^name = "AEOZ"$'),
    ("pyproject.toml", r'(?m)^include = \["aeoz\*"\]$'),
    ("pyproject.toml", r'(?m)^entrypoint = "aeoz\.applications\.aeoz\.main:run_eos"$'),
    ("src/aeoz/config/config.py", r'env_prefix="AEOZ_"'),
    ("src/aeoz/config/config.py", r'APP_PACKAGE: ClassVar\[str\] = "AEOZ"'),
    ("src/aeoz/config/config.py", r'APP_ENV_DIR: ClassVar\[str\] = "AEOZ_DIR"'),
    ("src/aeoz/config/config.py", r'APP_ENV_DATA_DIR: ClassVar\[str\] = "AEOZ_DATA_DIR"'),
    ("src/aeoz/config/config.py", r'APP_ENV_CONFIG_DIR: ClassVar\[str\] = "AEOZ_CONFIG_DIR"'),
    ("README.md", r"https://aeoz\.readthedocs\.io/"),
    ("Makefile", r"-m aeoz\.applications\.aeoz\.main\b"),
    ("Dockerfile", r'"-m", "aeoz\.applications\.aeoz\.main"'),
]

# The parent project's application name in a Python identifier, e.g. TestEOSdashConfig or
# "import main as eosdash"; AEOZ names it AEOZdash. Strings and comments may still name the
# legacy configuration keys and options that the migration maps.
EOSDASH_IDENTIFIER = re.compile(r"(?i)eos_?dash")

# Python files whose identifiers name EOSdash on purpose: the tests of its deprecated option and
# of the migration of its settings, and this test.
EOSDASH_IDENTIFIERS_ALLOWED = {
    "tests/test_aeozlayout.py",
    "tests/test_config.py",
    "tests/test_configmigrate.py",
}

COMPOSE_IMAGE = re.compile(r"(?m)^\s*image:\s*[\"']?([^\"'\s:]+)")
COMPOSE_CONTAINER = re.compile(r"(?m)^\s*container_name:\s*[\"']?([^\"'\s]+)")


def tracked_text_files() -> dict[str, str]:
    """Return the text of every file Git tracks, keyed by its repository path.

    Returns:
        dict[str, str]: Text by POSIX path relative to the repository root. Binary files and
        files missing from the working tree are left out.
    """
    try:
        listing = subprocess.run(
            ["git", "ls-files", "-z"],  # noqa: S607
            cwd=DIR_PROJECT_ROOT,
            capture_output=True,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError) as exc:
        pytest.skip(f"Not a Git checkout: {exc}")
    texts: dict[str, str] = {}
    for raw_path in listing.split(b"\0"):
        if not raw_path:
            continue
        path = raw_path.decode("utf-8")
        file_path = DIR_PROJECT_ROOT / path
        if not file_path.is_file():
            continue
        content = file_path.read_bytes()
        if b"\0" in content:
            continue
        texts[path] = content.decode("utf-8", errors="replace")
    return texts


def without_allowed(texts: dict[str, str]) -> dict[str, str]:
    """Return ``texts`` without the files that may name the parent project's layout.

    Args:
        texts (dict[str, str]): Text by repository path.

    Returns:
        dict[str, str]: The texts whose path is not in ``OLD_NAMES_ALLOWED``.
    """
    return {path: text for path, text in texts.items() if path not in OLD_NAMES_ALLOWED}


def find_hits(texts: dict[str, str], required_text: str, pattern: re.Pattern[str]) -> list[str]:
    """Return ``path:line: text`` for each line that matches ``pattern``.

    Args:
        texts (dict[str, str]): Text by repository path.
        required_text (str): Lowercase text every match contains; files without it are skipped.
        pattern (re.Pattern[str]): Pattern to search for.

    Returns:
        list[str]: One entry per matching line.
    """
    return [
        f"{path}:{number}: {line.strip()}"
        for path, text in texts.items()
        if required_text in text.lower() and pattern.search(text)
        for number, line in enumerate(text.splitlines(), start=1)
        if pattern.search(line)
    ]


def eosdash_identifiers(text: str) -> list[str]:
    """Return ``line: name`` for each Python identifier that names EOSdash.

    Args:
        text (str): Python source.

    Returns:
        list[str]: One entry per identifier; strings and comments are not identifiers.
    """
    return [
        f"{token.start[0]}: {token.string}"
        for token in tokenize.generate_tokens(io.StringIO(text).readline)
        if token.type == tokenize.NAME and EOSDASH_IDENTIFIER.search(token.string)
    ]


@pytest.fixture(scope="module")
def tracked_texts() -> dict[str, str]:
    """Text of the tracked files, read once per module."""
    return tracked_text_files()


class TestAeozLayout:
    """The tracked files follow the AEOZ layout, not the parent project's."""

    @pytest.mark.parametrize(
        ("aeoz_dir", "old_dir"),
        [("src/aeoz/", "src/akkudoktoreos/"), ("docs/eos/", "docs/akkudoktoreos/")],
    )
    def test_directories(self, tracked_texts: dict[str, str], aeoz_dir: str, old_dir: str) -> None:
        """The package and the EOS documentation live in their AEOZ directories."""
        assert any(path.startswith(aeoz_dir) for path in tracked_texts)
        assert [path for path in tracked_texts if path.startswith(old_dir)] == []

    @pytest.mark.parametrize(("path", "pattern"), AEOZ_SETTINGS)
    def test_settings(self, tracked_texts: dict[str, str], path: str, pattern: str) -> None:
        """Distribution, package, environment prefix and default directories use AEOZ."""
        assert re.search(pattern, tracked_texts[path]), f"{path} lacks {pattern}"

    @pytest.mark.parametrize("old_name", list(OLD_NAMES))
    def test_no_old_names(self, tracked_texts: dict[str, str], old_name: str) -> None:
        """No tracked file names the parent project's layout, except history and the mapping."""
        assert find_hits(without_allowed(tracked_texts), *OLD_NAMES[old_name]) == []

    def test_no_eosdash_identifiers(self, tracked_texts: dict[str, str]) -> None:
        """Python names call the application AEOZdash, not EOSdash (ADR 0017)."""
        hits = [
            f"{path}:{hit}"
            for path, text in tracked_texts.items()
            if path.endswith(".py")
            and path not in EOSDASH_IDENTIFIERS_ALLOWED
            and "dash" in text.lower()
            for hit in eosdash_identifiers(text)
        ]
        assert hits == []


class TestComposeFile:
    """The Docker compose file runs the AEOZ image."""

    def test_image(self, tracked_texts: dict[str, str]) -> None:
        """The image is ``b0661/aeoz``; Docker accepts only lowercase repository names."""
        assert COMPOSE_IMAGE.findall(tracked_texts["docker-compose.yaml"]) == ["b0661/aeoz"]

    def test_container_name(self, tracked_texts: dict[str, str]) -> None:
        """The container is named ``aeoz``."""
        assert COMPOSE_CONTAINER.findall(tracked_texts["docker-compose.yaml"]) == ["aeoz"]


class TestLayoutPatterns:
    """The patterns tell the parent project's names from AEOZ names and unrelated text."""

    @pytest.mark.parametrize(
        ("source", "hits"),
        [
            ("class TestEOSdashConfig:\n    pass\n", ["1: TestEOSdashConfig"]),
            ("from x import main as eosdash\n", ["1: eosdash"]),
            ("def _eos_dash_app():\n    pass\n", ["1: _eos_dash_app"]),
            ("MIGRATION = {'eosdash/plan': 'applications/aeozdash/plan'}\n", []),
            ("# EOSdash was removed (ADR 0017)\nx = 1\n", []),
            ("def aeozdash_app():\n    pass\n", []),
        ],
    )
    def test_eosdash_identifiers(self, source: str, hits: list[str]) -> None:
        """Identifiers count; strings, comments and AEOZdash names do not."""
        assert eosdash_identifiers(source) == hits

    @pytest.mark.parametrize(
        ("old_name", "line", "matches"),
        [
            ("package akkudoktoreos", "from akkudoktoreos.core import version", True),
            ("package akkudoktoreos", "Akkudoktor-EOS/EOS#1550", False),
            ("default directory net.akkudoktor.eos", "~/.config/net.akkudoktor.eos", True),
            ("default directory net.akkudoktor.eos", "net-akkudoktor-eos", False),
            ("distribution or docs host akkudoktor-eos", "akkudoktor-eos.readthedocs.io", True),
            ("distribution or docs host akkudoktor-eos", "Akkudoktor-EOS", False),
            ("image akkudoktor/eos", "docker pull akkudoktor/eos:latest", True),
            ("image akkudoktor/eos", "docker pull akkudoktor/aeoz:v1", True),
            ("image akkudoktor/eos", "https://akkudoktor.net/c/der-akkudoktor/eos", False),
            ("image akkudoktor/eos", "akkudoktor/eosdash", False),
            ("default directory author APP_AUTHOR", 'APP_AUTHOR: ClassVar[str] = "x"', True),
            ("default directory author APP_AUTHOR", "APP_AUTHORS", False),
            ("repository or image b0661/eos", "https://github.com/b0661/EOS/issues", True),
            ("repository or image b0661/eos", "Docker Hub (`b0661/eos`)", True),
            ("repository or image b0661/eos", "ghcr.io/b0661/eos:latest", True),
            ("repository or image b0661/eos", "https://github.com/b0661/EOSX", False),
            ("repository or image b0661/eos", "docker pull b0661/aeoz", False),
            ("environment prefix EOS_", "EOS_SERVER__PORT=8603", True),
            ("environment prefix EOS_", "      - EOS_DIR=/data", True),
            ("environment prefix EOS_", "AEOZ_SERVER__PORT=8603", False),
            ("environment prefix EOS_", "EOS_Control_Dispatch.png", False),
            ("User-Agent Akkudoktor-EOS/", 'USER_AGENT = "Akkudoktor-EOS/Prices"', True),
            ("User-Agent Akkudoktor-EOS/", "Refs: Akkudoktor-EOS/EOS#1550", False),
            ("User-Agent Akkudoktor-EOS/", 'USER_AGENT = "AEOZ/Prices"', False),
        ],
    )
    def test_old_names(self, old_name: str, line: str, matches: bool) -> None:
        """Each old-name pattern matches the old name and nothing next to it."""
        required_text, pattern = OLD_NAMES[old_name]
        assert bool(pattern.search(line)) is matches
        if matches:
            assert required_text in line.lower()

    @pytest.mark.parametrize(
        ("compose", "images"),
        [
            ('    image: "b0661/aeoz:${VERSION}"', ["b0661/aeoz"]),
            ("    image: b0661/AEOZ:latest", ["b0661/AEOZ"]),
            ("    # image: none", []),
        ],
    )
    def test_compose_image(self, compose: str, images: list[str]) -> None:
        """The image pattern takes the repository without the tag."""
        assert COMPOSE_IMAGE.findall(compose) == images

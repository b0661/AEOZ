"""Tests for the script that checks release pull requests."""

import dataclasses
import importlib.util
import subprocess
from pathlib import Path
from types import ModuleType

import pytest


def _load_script() -> ModuleType:
    """Load the script directly from its source file.

    Returns:
        The imported script module.

    Raises:
        ImportError: If the module cannot be loaded.
    """
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "check_release_pr.py"
    spec = importlib.util.spec_from_file_location("check_release_pr", script_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load the script from {script_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_check = _load_script()

HEAD = "# Changelog\n\n"
OLD_RELEASE = "## 0.4.1 (2026-12-25)\n\n### Fixes\n\n- Old fix.\n"
BREAKING = "### Read before upgrading\n\n- **Breaking: a setting is removed.**\n\n"
CHANGELOG = f"{HEAD}## Unreleased\n\n## 0.5.0 (2026-12-31)\n\n{BREAKING}{OLD_RELEASE}"
VALID = _check.Release(
    changes=[
        ("M", "src/aeoz/core/version.py"),
        ("M", "src/aeoz/core/_version_date.py"),
        ("M", "docs/_generated/openapi.md"),
        ("M", "CHANGELOG.md"),
        ("D", "changelog.d/setting.breaking.md"),
    ],
    fragments=["changelog.d/README.md"],
    base_version_py='VERSION_BASE = "0.4.1.dev"\n',
    version_py='VERSION_BASE = "0.5.0"\n',
    version_date_py='VERSION_DATE = "2026-12-31T10:00:00Z"\n',
    changelog=CHANGELOG,
)


class TestCheckRelease:
    """The changes a release pull request may make."""

    @pytest.mark.parametrize(
        "changes",
        [
            {},
            {
                "version_py": 'VERSION_BASE = "0.4.2"\n',
                "changelog": CHANGELOG.replace("0.5.0", "0.4.2").replace(BREAKING, ""),
            },
            {"base_version_py": 'VERSION_BASE = "0.5.0rc1.dev"\n'},
        ],
        ids=["breaking-raises-the-minor-version", "patch-without-breaking", "final-after-rc"],
    )
    def test_valid_release_passes(self, changes: dict[str, str]) -> None:
        assert _check.check_release(dataclasses.replace(VALID, **changes)) == []

    @pytest.mark.parametrize(
        ("changes", "problem"),
        [
            ({"changes": [("M", "src/aeoz/core/ems.py")]}, "src/aeoz/core/ems.py: a release"),
            ({"changes": [("A", "changelog.d/x.fix.md")]}, "deletes the fragments only"),
            ({"fragments": ["changelog.d/x.fix.md"]}, "changelog.d/x.fix.md: the fragment is left"),
            ({"version_py": 'VERSION_BASE = "0.5.0.dev"\n'}, "is a development version"),
            (
                {"version_date_py": 'VERSION_DATE = "2027-01-02T10:00:00Z"\n'},
                "expected the heading ## 0.5.0 (2027-01-02)",
            ),
            (
                {"changelog": CHANGELOG.replace("## Unreleased\n", "## Unreleased\n\n- Entry.\n")},
                "directly below an empty ## Unreleased, found - Entry.",
            ),
            (
                {
                    "version_py": 'VERSION_BASE = "0.4.2"\n',
                    "changelog": CHANGELOG.replace("0.5.0", "0.4.2"),
                },
                "must raise the minor version of 0.4.1.dev (0.x)",
            ),
            (
                {
                    "base_version_py": 'VERSION_BASE = "1.2.0.dev"\n',
                    "version_py": 'VERSION_BASE = "1.3.0"\n',
                    "changelog": CHANGELOG.replace("0.5.0", "1.3.0"),
                },
                "must raise the major version of 1.2.0.dev",
            ),
        ],
        ids=[
            "other-file",
            "added-fragment",
            "fragment-left",
            "development-version",
            "wrong-date",
            "unreleased-not-empty",
            "breaking-patch-0x",
            "breaking-minor-1x",
        ],
    )
    def test_problem_is_reported(self, changes: dict[str, object], problem: str) -> None:
        problems = _check.check_release(dataclasses.replace(VALID, **changes))
        assert any(problem in line for line in problems), problems


@pytest.mark.parametrize("base_version", ["0.5.0", "0.5.0.dev"], ids=["base", "dev-marker"])
def test_released_version_is_reported(base_version: str) -> None:
    """``0.5.0.dev`` marks the development after the release of 0.5.0."""
    release = dataclasses.replace(VALID, base_version_py=f'VERSION_BASE = "{base_version}"\n')
    assert _check.check_release(release) == [
        f"src/aeoz/core/version.py: the version 0.5.0 must be higher than {base_version}"
    ]


def test_main_reads_the_release_from_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The branch and its merge base come from git; a fragment left is a problem."""
    identity = {
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    for name, value in identity.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)

    def git(*args: str) -> None:
        subprocess.run(["git", *args], capture_output=True, check=True)

    def write(path: str, text: str) -> None:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_text(text, encoding="utf-8")

    git("init", "-q", "-b", "main")
    write(_check.VERSION_FILE, VALID.base_version_py)
    write(_check.VERSION_DATE_FILE, 'VERSION_DATE = "2026-12-25T07:37:52Z"\n')
    write(_check.CHANGELOG_FILE, f"{HEAD}## Unreleased\n\n{OLD_RELEASE}")
    write(_check.FRAGMENTS_README, "# Changelog fragments\n")
    write("changelog.d/setting.breaking.md", "A setting is removed.\n")
    write("changelog.d/other.fix.md", "A fix.\n")
    git("add", ".")
    git("commit", "-q", "-m", "base")
    git("switch", "-q", "-c", "release")
    write(_check.VERSION_FILE, VALID.version_py)
    write(_check.VERSION_DATE_FILE, VALID.version_date_py)
    write(_check.CHANGELOG_FILE, CHANGELOG)
    git("rm", "-q", "changelog.d/setting.breaking.md")
    git("commit", "-q", "-am", "release")

    assert _check.main(["--git-base", "main"]) == 1
    assert capsys.readouterr().err == (
        "changelog.d/other.fix.md: the fragment is left; run scripts/changelog_collect.py "
        "--release\n"
    )

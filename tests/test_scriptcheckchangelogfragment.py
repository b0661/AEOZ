"""Tests for the script that warns about a missing changelog fragment."""

import subprocess
from pathlib import Path

import pytest
from conftest import load_script

_check = load_script("check_changelog_fragment")


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (["src/aeoz/core/ems.py"], True),
        (["changelog.d/README.md", "docs/develop/release.md"], True),
        (["tests/test_ems.py"], False),
        (["src/aeoz/core/ems.py", "changelog.d/ems.fix.md"], False),
        (["src/aeoz/core/version.py", "changelog.d/ems.fix.md"], False),
    ],
    ids=["source", "readme-is-no-fragment", "tests-only", "with-fragment", "release"],
)
def test_needs_fragment(paths: list[str], expected: bool) -> None:
    """A release pull request deletes the fragments; a deleted fragment counts as one."""
    assert _check.needs_fragment(paths) is expected


def test_main_warns_as_a_github_annotation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The warning never fails the check."""
    identity = {
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
        "GITHUB_ACTIONS": "true",
    }
    for name, value in identity.items():
        monkeypatch.setenv(name, value)
    monkeypatch.chdir(tmp_path)

    def git(*args: str) -> None:
        subprocess.run(["git", *args], capture_output=True, check=True)

    git("init", "-q", "-b", "main")
    git("commit", "-q", "--allow-empty", "-m", "base")
    git("switch", "-q", "-c", "feature")
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    git("add", "app.py")
    git("commit", "-q", "-m", "feature")

    assert _check.main(["--git-base", "main"]) == 0
    assert capsys.readouterr().out.startswith("::warning title=Changelog fragment::")

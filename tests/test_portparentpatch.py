"""Tests for ``scripts/port_parent_patch.py``, which ports parent-project commits."""

import re
import subprocess
import sys
from pathlib import Path
from typing import Optional

import pytest

DIR_PROJECT_ROOT = Path(__file__).parent.parent
if str(DIR_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(DIR_PROJECT_ROOT))

from scripts import port_parent_patch  # noqa: E402


class TestPortParentPatch:
    """``scripts/port_parent_patch.py`` merges a parent-project commit into AEOZ."""

    @staticmethod
    def quotes(source: str, path: str) -> str:
        """A formatter that, like ruff, writes double quotes."""
        return source.replace("'", '"')

    @staticmethod
    def commit(repo: Path, files: dict[str, Optional[str | bytes]], message: str) -> None:
        """Write, or delete for ``None``, the files and commit them as the parent project."""
        for name, content in files.items():
            path = repo / name
            if content is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                path.write_bytes(content)
            else:
                path.write_text(content, encoding="utf-8", newline="")
        identity = ["-c", "user.name=Parent", "-c", "user.email=parent@example.invalid"]
        subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
        subprocess.run(
            ["git", *identity, "-c", "commit.gpgsign=false", "commit", "-q", "-m", message],
            cwd=repo,
            check=True,
        )

    @pytest.fixture
    def repo(self, tmp_path: Path) -> Path:
        """A parent history of two commits; the work tree then holds the AEOZ files.

        The files are written with LF line endings, also on Windows, as ``.gitattributes`` keeps
        them in the AEOZ work tree.
        """
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
        before = "from akkudoktoreos.core import x\n\nNAME = 'eos'\nLIMIT = 1\n"
        self.commit(
            tmp_path,
            {
                "src/akkudoktoreos/core/limits.py": before,
                "src/akkudoktoreos/server/dash/old.py": "A = 1\n",
                "src/akkudoktoreos/gone.py": "B = 1\n",
                "src/akkudoktoreos/core/oldname.py": "C = 1\n",
                "src/akkudoktoreos/core/flag.py": "F = 1",
                "src/akkudoktoreos/core/style.py": "S = 'a'\n",
                "docs/akkudoktoreos/logo.png": b"\x89PNG\xff1",
                "CHANGELOG.md": "# Changelog\n",
            },
            "parent before",
        )
        self.commit(
            tmp_path,
            {
                "src/akkudoktoreos/core/limits.py": before.replace("LIMIT = 1", "LIMIT = 2"),
                "src/akkudoktoreos/server/dash/old.py": "A = 2\n",
                "src/akkudoktoreos/gone.py": None,
                "src/akkudoktoreos/core/new.py": "from akkudoktoreos.core import y\n",
                "src/akkudoktoreos/core/oldname.py": None,
                "src/akkudoktoreos/core/newname.py": "C = 1\n",
                "src/akkudoktoreos/core/flag.py": "F = 2",
                "src/akkudoktoreos/core/style.py": 'S = "a"\n',
                "docs/akkudoktoreos/logo.png": b"\x89PNG\xff2",
                "CHANGELOG.md": "# Changelog\n\n- parent\n",
                "changelog.d/limits.fix.md": "EOS limits.\n",
            },
            "parent change",
        )
        subprocess.run(
            ["git", "rm", "-q", "-r", "src", "docs", "changelog.d"], cwd=tmp_path, check=True
        )
        renamed = tmp_path / "src/aeoz/core/oldname.py"
        renamed.parent.mkdir(parents=True)
        renamed.write_text("C = 1\n", encoding="utf-8", newline="")
        aeoz = tmp_path / "src/aeoz/core/limits.py"
        aeoz.write_text(
            'from aeoz.core import x\n\nAEOZ_ONLY = True\nNAME = "eos"\nLIMIT = 1\n',
            encoding="utf-8",
            newline="",
        )
        return tmp_path

    @pytest.mark.parametrize(
        ("parent_path", "aeoz_path"),
        [
            ("src/akkudoktoreos/server/eos.py", "src/aeoz/applications/aeoz/main.py"),
            (
                "src/akkudoktoreos/server/dash/bokeh.py",
                "src/aeoz/applications/aeozdash/components/plot.py",
            ),
            ("src/akkudoktoreos/core/ems.py", "src/aeoz/core/ems.py"),
            ("docs/akkudoktoreos/configuration.md", "docs/eos/configuration.md"),
            ("tests/test_eosdashconfig.py", "tests/test_aeozdashconfig.py"),
            ("tests/test_homeassistant.py", "tests/test_adapthomeassistant.py"),
            ("changelog.d/README.md", None),
            ("src/akkudoktoreos/server/dash/translations/de.json", None),
        ],
    )
    def test_maps_paths(self, parent_path: str, aeoz_path: Optional[str]) -> None:
        assert port_parent_patch.map_path(parent_path) == aeoz_path

    def test_aeozdash_modules_are_where_the_map_puts_them(self) -> None:
        """A moved or renamed AEOZdash page or component is moved in AEOZDASH_MODULES too."""
        missing = [
            module
            for module in port_parent_patch.AEOZDASH_MODULES
            if not (
                home := port_parent_patch.map_path(f"src/akkudoktoreos/server/dash/{module}.py")
            )
            or not (port_parent_patch.REPO_ROOT / home).is_file()
        ]
        assert missing == []

    def test_renames_package_references_only(self) -> None:
        """Imports and dotted names of AEOZ modules; host names and paths are mapped by meaning."""
        source = (
            "import akkudoktoreos\nimport akkudoktoreos.core as core\n"
            "from akkudoktoreos.core import x\nlogger = 'akkudoktoreos.core.ems'\n"
            "from akkudoktoreos.server.dash.plan import Plan\n"
            "URL = 'https://akkudoktoreos.readthedocs.io'\nPATH = 'src/akkudoktoreos/core'\n"
        )
        assert port_parent_patch.rename_package(source, frozenset({"core"})) == (
            "import aeoz\nimport aeoz.core as core\nfrom aeoz.core import x\n"
            "logger = 'aeoz.core.ems'\nfrom aeoz.applications.aeozdash.pages.plan import Plan\n"
            "URL = 'https://akkudoktoreos.readthedocs.io'\n"
            "PATH = 'src/akkudoktoreos/core'\n"
        )

    @pytest.mark.parametrize(("formatted", "status"), [(True, "merged"), (False, "conflict")])
    def test_formats_both_sides(self, repo: Path, formatted: bool, status: str) -> None:
        """The parent writes single quotes; AEOZ's formatting makes its context match."""
        formatter = self.quotes if formatted else None
        results = port_parent_patch.port_commit(
            "HEAD", ["src/akkudoktoreos/core/limits.py"], repo=repo, formatter=formatter
        )
        assert [r.status for r in results] == [status]
        merged = (repo / "src/aeoz/core/limits.py").read_text(encoding="utf-8")
        if formatted:
            assert merged == (
                'from aeoz.core import x\n\nAEOZ_ONLY = True\nNAME = "eos"\nLIMIT = 2\n'
            )
        else:
            assert "<<<<<<< AEOZ" in merged

    def test_reports_each_file(self, repo: Path) -> None:
        results = port_parent_patch.port_commit("HEAD", repo=repo, formatter=self.quotes)
        by_path = {r.parent_path: (r.status, r.aeoz_path) for r in results}
        assert by_path == {
            "CHANGELOG.md": ("skipped", None),
            "changelog.d/limits.fix.md": ("added", "changelog.d/limits.fix.md"),
            "src/akkudoktoreos/core/limits.py": ("merged", "src/aeoz/core/limits.py"),
            "src/akkudoktoreos/core/new.py": ("added", "src/aeoz/core/new.py"),
            "src/akkudoktoreos/gone.py": ("deleted", "src/aeoz/gone.py"),
            "src/akkudoktoreos/server/dash/old.py": (
                "no-home",
                "src/aeoz/applications/aeozdash/old.py",
            ),
            "src/akkudoktoreos/core/newname.py": ("renamed", "src/aeoz/core/newname.py"),
            "src/akkudoktoreos/core/flag.py": ("no-home", "src/aeoz/core/flag.py"),
            "src/akkudoktoreos/core/style.py": ("no-home", "src/aeoz/core/style.py"),
            "docs/akkudoktoreos/logo.png": ("binary", "docs/eos/logo.png"),
        }
        assert (repo / "src/aeoz/core/newname.py").exists()
        notes = {r.parent_path: r.note for r in results if r.note}
        assert notes == {"changelog.d/limits.fix.md": port_parent_patch.FRAGMENT_NOTE}
        fragment = [r for r in results if r.parent_path == "changelog.d/limits.fix.md"]
        assert port_parent_patch.exit_code(fragment) == 0
        assert not (repo / "src/aeoz/core/oldname.py").exists()
        added = (repo / "src/aeoz/core/new.py").read_text(encoding="utf-8")
        assert added == "from aeoz.core import y\n"
        compact = port_parent_patch.report(results)
        assert "Ported 10 file(s)" in compact
        assert "no-home        src/aeoz/applications/aeozdash/old.py" in compact
        assert "merged         src/aeoz/core/limits.py" not in compact
        detailed = port_parent_patch.report(results, verbose=True)
        assert "merged         src/aeoz/core/limits.py" in detailed

    def test_output_writes_the_patch_only(
        self, repo: Path, tmp_path_factory: pytest.TempPathFactory
    ) -> None:
        """The patch holds git headers and changed files; the result lists what it leaves out."""
        patch = tmp_path_factory.mktemp("patch") / "parent.patch"
        results = port_parent_patch.port_commit(
            "HEAD",
            ["src/akkudoktoreos/core", "docs"],
            repo=repo,
            formatter=self.quotes,
            output=patch,
        )
        text = patch.read_text(encoding="utf-8")
        assert "+++ b/src/aeoz/core/limits.py\n" in text
        assert "-LIMIT = 1\n+LIMIT = 2\n" in text
        assert "-F = 1\n\\ No newline at end of file\n+F = 2\n\\ No newline" in text
        assert "rename from src/aeoz/core/oldname.py\nrename to src/aeoz/core/newname.py\n" in text
        # The parent only reformatted style.py: after formatting nothing is left to patch.
        assert "style.py" not in text
        assert [(r.status, r.aeoz_path) for r in results] == [("binary", "docs/eos/logo.png")]
        assert not (repo / "src/aeoz/core/new.py").exists()

    def test_paths_keep_both_sides_of_a_rename(self, repo: Path) -> None:
        """A rename is found by its old path, too."""
        results = port_parent_patch.port_commit(
            "HEAD", ["src/akkudoktoreos/core/oldname.py"], repo=repo, formatter=self.quotes
        )
        assert [(r.status, r.parent_path) for r in results] == [
            ("renamed", "src/akkudoktoreos/core/newname.py")
        ]

    def test_ruff_version_is_the_pre_commit_pin(self) -> None:
        assert re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", port_parent_patch.ruff_version())

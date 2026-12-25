"""Tests for the script that commits as an agent after the checks of the git hooks."""

import importlib.util
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

import pytest

GOOD_MESSAGE = "test: add x\n\nAssisted-by: Claude Code (claude-opus-5-5)\n"


def _load_script() -> ModuleType:
    """Load the script directly from its source file.

    Returns:
        The imported script module.

    Raises:
        ImportError: If the module cannot be loaded.
    """
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "agent_commit.py"
    spec = importlib.util.spec_from_file_location("agent_commit", script_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load the script from {script_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


agent_commit_script = _load_script()


class FakeRunner:
    """Records the commands and answers them like git, pre-commit and commitizen would."""

    def __init__(
        self,
        staged: Sequence[str] = ("a.py",),
        head_files: Sequence[str] = (),
        hook_codes: Sequence[int] = (0,),
        cz_code: int = 0,
        ident_code: int = 0,
    ) -> None:
        self.ident_code = ident_code
        self.staged = list(staged)
        self.head_files = list(head_files)
        self.hook_codes = list(hook_codes)
        self.cz_code = cz_code
        self.commands: list[list[str]] = []

    def __call__(self, command: Sequence[str]) -> "subprocess.CompletedProcess[str]":
        """Answer one command."""
        command = list(command)
        self.commands.append(command)
        stdout, code = "", 0
        if command[:2] == ["git", "diff"]:
            stdout = "\n".join(self.staged)
        elif command[:2] == ["git", "diff-tree"]:
            stdout = "\n".join(self.head_files)
        elif command[:2] == ["git", "var"]:
            code = self.ident_code
        elif command[1:3] == ["-m", "pre_commit"]:
            code = self.hook_codes.pop(0)
        elif command[1:3] == ["-m", "commitizen"]:
            code = self.cz_code
        return subprocess.CompletedProcess(command, code, stdout, "")

    def ran(self, *prefix: str) -> list[list[str]]:
        """The recorded commands that start with the prefix."""
        return [c for c in self.commands if c[: len(prefix)] == list(prefix)]

    @property
    def committed(self) -> bool:
        """Whether the commit command ran."""
        return bool(self.ran("git", "-c", "core.hooksPath=/dev/null", "commit"))


@pytest.fixture
def workdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A working directory with the files the fake git names."""
    monkeypatch.chdir(tmp_path)
    for name in ("a.py", "b.py", "c.py"):
        (tmp_path / name).write_text("x = 1\n", encoding="utf-8")
    return tmp_path


def message(workdir: Path, text: str = GOOD_MESSAGE) -> Path:
    """Write a commit message file."""
    path = workdir / "msg.txt"
    path.write_text(text, encoding="utf-8")
    return path


class TestAgentCommit:
    """The commit happens only after every check passed."""

    def test_commits_after_the_checks(self, workdir: Path) -> None:
        """Identity, staging, hooks and message check run in this order, then the commit."""
        run = FakeRunner()
        assert agent_commit_script.agent_commit(message(workdir), ["a.py"], run=run) == 0

        assert run.commands[:3] == [
            ["git", "var", "GIT_AUTHOR_IDENT"],
            ["git", "var", "GIT_COMMITTER_IDENT"],
            ["git", "add", "--", "a.py"],
        ]
        assert run.ran(sys.executable, "-m", "pre_commit") == [
            [sys.executable, "-m", "pre_commit", "run", "--files", "a.py"]
        ]
        assert run.commands[-1] == [
            "git",
            "-c",
            "core.hooksPath=/dev/null",
            "commit",
            "-q",
            "-F",
            str(workdir / "msg.txt"),
        ]

    def test_failing_hooks_stop_the_commit(self, workdir: Path) -> None:
        """Hooks that fail again after their fixes leave the commit out (the ';' mistake)."""
        run = FakeRunner(hook_codes=(1, 1))
        assert agent_commit_script.agent_commit(message(workdir), ["a.py"], run=run) == 1
        assert not run.committed
        assert not run.ran(sys.executable, "-m", "commitizen")

    def test_fixes_of_the_hooks_are_staged_and_checked(self, workdir: Path) -> None:
        """A hook that fixed files fails once; the fixes are staged and the second run passes."""
        run = FakeRunner(hook_codes=(1, 0))
        assert agent_commit_script.agent_commit(message(workdir), ["a.py"], run=run) == 0
        assert len(run.ran(sys.executable, "-m", "pre_commit")) == 2
        assert run.ran("git", "add") == [["git", "add", "--", "a.py"], ["git", "add", "--", "a.py"]]

    def test_rejected_message_stops_the_commit(self, workdir: Path) -> None:
        run = FakeRunner(cz_code=1)
        assert agent_commit_script.agent_commit(message(workdir), ["a.py"], run=run) == 1
        assert not run.committed

    def test_message_without_assisted_by_stops_the_commit(
        self, workdir: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Agent commits carry the trailer (commit-messages skill)."""
        run = FakeRunner()
        path = message(workdir, "test: add x\n")
        assert agent_commit_script.agent_commit(path, ["a.py"], run=run) == 1
        assert not run.committed
        assert "Assisted-by" in capsys.readouterr().err

    @pytest.mark.parametrize(
        ("ident_code", "message_name", "problem"),
        [(128, "msg.txt", "git does not know the author"), (0, "gone.txt", "does not exist")],
        ids=["unknown-identity", "missing-message-file"],
    )
    def test_missing_precondition_stages_nothing(
        self,
        workdir: Path,
        capsys: pytest.CaptureFixture[str],
        ident_code: int,
        message_name: str,
        problem: str,
    ) -> None:
        """A clear message instead of a traceback or a failure of ``git commit`` at the end."""
        message(workdir)
        run = FakeRunner(ident_code=ident_code)
        assert agent_commit_script.agent_commit(workdir / message_name, ["a.py"], run=run) == 1
        assert not run.ran("git", "add")
        assert problem in capsys.readouterr().err

    def test_nothing_staged_commits_nothing(self, workdir: Path) -> None:
        run = FakeRunner(staged=())
        assert agent_commit_script.agent_commit(message(workdir), [], run=run) == 1
        assert not run.committed

    def test_amend_checks_the_files_of_head(self, workdir: Path) -> None:
        """An amend without new changes still runs the hooks on the files of the commit."""
        run = FakeRunner(staged=(), head_files=("b.py", "gone.py"))
        assert agent_commit_script.agent_commit(message(workdir), [], amend=True, run=run) == 0
        assert run.ran(sys.executable, "-m", "pre_commit") == [
            [sys.executable, "-m", "pre_commit", "run", "--files", "b.py"]
        ]
        assert run.commands[-1][-1] == "--amend"

    def test_main_parses_the_command_line(
        self, workdir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls: list[tuple[Path, list[str], bool]] = []

        def fake(message_file: Path, paths: list[str], amend: bool = False) -> int:
            calls.append((message_file, paths, amend))
            return 0

        monkeypatch.setattr(agent_commit_script, "agent_commit", fake)
        assert agent_commit_script.main(["-F", "msg.txt", "--amend", "--", "a.py", "b.py"]) == 0
        assert calls == [(Path("msg.txt"), ["a.py", "b.py"], True)]

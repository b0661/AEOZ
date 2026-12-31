"""Port the changes of a parent-project commit into the AEOZ work tree.

Takes one commit of the parent project Akkudoktor-EOS and merges its changes into the
files of AEOZ, as step 6 of the ``parent-project-port`` skill does by hand:

1. Lists the files the commit changes against its first parent (renames detected as
   ``git diff -M30`` does) and skips generated files (``SKIPPED_PATHS``).
2. Maps each path to its AEOZ home (``PATH_MAP``). A changed file whose home does not
   exist has no AEOZ home and is only reported.
3. Brings both sides of the commit, before and after, into the shape of AEOZ code:
   references to the parent package ``akkudoktoreos`` that name a package or module of
   AEOZ become ``aeoz``, and Python files get AEOZ's import order and formatting (ruff
   with the AEOZ configuration). The parent project leaves most of its tests
   unformatted, AEOZ formats them; without this step every hunk in such a file would
   conflict.
4. Merges each file with ``git merge-file``: the AEOZ file, the commit's file before as
   base, the commit's file after as theirs. Conflicts stay as conflict markers in the
   work tree, like ``git apply --3way``.

The report names each file with its result. The merged files are not staged.

Usage::

    uv run python scripts/port_parent_patch.py <commit> [paths ...]
    uv run python scripts/port_parent_patch.py <commit> --output parent.patch

``paths`` limits the port to files whose parent path, before or after the commit,
starts with one of them. ``--output`` writes the mapped and formatted patch instead of
merging. ``--no-format`` skips the ruff step.

ruff runs through ``uvx`` in the version pinned in ``.pre-commit-config.yaml``, the
same ruff the pre-commit hooks use.
"""

import argparse
import difflib
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent

# Parent paths that are generated or kept separately in AEOZ: regenerate them. The parent's
# changelog fragments are ported like any file (the port skill rewords them for AEOZ).
SKIPPED_PATHS: tuple[str, ...] = (
    r"CHANGELOG\.md",
    r"changelog\.d/README\.md",
    r"openapi\.json",
    r"docs/_generated/.*",
    r".*/translations/[^/]+\.json",
)

# The AEOZdash module of a module of parent EOSdash (``server/dash/<module>.py``), dotted below
# ``aeoz.applications.aeozdash``: its pages in ``pages/``, its components in ``components/`` and
# the configuration edit card in ``components/configcard/`` (ADR 0024); ``bokeh`` became
# ``components.plot`` (ADR 0026), the wizard the package ``pages.wizard`` with its page in
# ``page`` and one module per step (ADR 0028). Other modules keep the package root and their name.
AEOZDASH_MODULES: dict[str, str] = {
    **{
        module: f"pages.{module}"
        for module in (
            "about",
            "admin",
            "configuration",
            "control",
            "plan",
            "prediction",
            "profile",
        )
    },
    "wizard": "pages.wizard.page",
    **{module: f"components.{module}" for module in ("footer", "markdown", "runlog", "theme")},
    "bokeh": "components.plot",
    **{
        module: f"components.configcard.{module}"
        for module in ("carditems", "itemscard", "mapcard", "uihints")
    },
}

# Parent path -> AEOZ path, first match wins (the AEOZ layout of the parent-project-port
# skill, by path; everything else is mapped by meaning).
PATH_MAP: tuple[tuple[str, str], ...] = (
    (r"src/akkudoktoreos/server/eos\.py", "src/aeoz/applications/aeoz/main.py"),
    *(
        (
            rf"src/akkudoktoreos/server/dash/{module}\.py",
            f"src/aeoz/applications/aeozdash/{target.replace('.', '/')}.py",
        )
        for module, target in AEOZDASH_MODULES.items()
    ),
    (r"src/akkudoktoreos/server/dash/(.*)", r"src/aeoz/applications/aeozdash/\1"),
    (r"src/akkudoktoreos/(.*)", r"src/aeoz/\1"),
    (r"docs/akkudoktoreos/(.*)", r"docs/eos/\1"),
    (r"tests/test_serverendpoint\.py", "tests/test_aeozapiendpoint.py"),
    (r"tests/test_homeassistant\.py", "tests/test_adapthomeassistant.py"),
    (r"tests/test_eosdash([a-z0-9]*)\.py", r"tests/test_aeozdash\1.py"),
)

# Parent modules that AEOZ moved, as dotted names (the modules of PATH_MAP), a module before the
# package that contains it.
MODULE_MAP: tuple[tuple[str, str], ...] = (
    *(
        (f"akkudoktoreos.server.dash.{module}", f"aeoz.applications.aeozdash.{target}")
        for module, target in AEOZDASH_MODULES.items()
    ),
    ("akkudoktoreos.server.dash", "aeoz.applications.aeozdash"),
    ("akkudoktoreos.server.eos", "aeoz.applications.aeoz.main"),
)

# A ported changelog fragment is reworded for AEOZ (BRANCH-SYNC.md of the port skill).
FRAGMENTS_DIR = "changelog.d/"
FRAGMENT_NOTE = "changelog fragment: reword for AEOZ"
# The note of a file merged without formatting; such a file needs attention.
UNFORMATTED_NOTE = "unformatted"

# Results that need the porter's attention; ``main`` exits with 1 when one occurs.
ATTENTION = frozenset({"conflict", "no-home", "exists", "deleted", "binary"})

Formatter = Callable[[str, str], str]


class FormatError(RuntimeError):
    """ruff could not sort or format a file."""


@dataclass(frozen=True)
class FileResult:
    """The result of porting one file of the parent commit.

    ``status`` is one of ``merged``, ``conflict``, ``added``, ``exists``, ``no-home``,
    ``deleted``, ``renamed``, ``unchanged``, ``binary``, ``skipped`` and, with
    ``--output``, ``patched``. ``note`` tells when the file was ported without formatting,
    and that a ported changelog fragment needs AEOZ wording.
    """

    parent_path: str
    aeoz_path: Optional[str]
    status: str
    conflicts: int = 0
    note: str = ""


def git(*args: str, cwd: Path = REPO_ROOT) -> str:
    """Run git and return its output.

    Args:
        *args: The arguments of git.
        cwd: The repository.

    Returns:
        The standard output.

    Raises:
        subprocess.CalledProcessError: If git fails.
    """
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout


def map_path(parent_path: str) -> Optional[str]:
    """Map a parent path to its AEOZ path.

    Args:
        parent_path: The path in the parent project, relative to its root.

    Returns:
        The AEOZ path, or ``None`` for a skipped file (``SKIPPED_PATHS``).
    """
    if any(re.fullmatch(pattern, parent_path) for pattern in SKIPPED_PATHS):
        return None
    for pattern, replacement in PATH_MAP:
        if re.fullmatch(pattern, parent_path):
            return re.sub(pattern, replacement, parent_path)
    return parent_path


def aeoz_modules(repo: Path = REPO_ROOT) -> frozenset[str]:
    """The names of the top-level packages and modules of ``src/aeoz``.

    Args:
        repo: The AEOZ repository.

    Returns:
        The names, e.g. ``core`` and ``utils``.
    """
    package = repo / "src" / "aeoz"
    if not package.is_dir():
        return frozenset()
    return frozenset(
        path.stem
        for path in package.iterdir()
        if (path.is_dir() and not path.name.startswith(("_", "."))) or path.suffix == ".py"
    )


def rename_package(text: str, modules: frozenset[str]) -> str:
    """Rename references to the parent package ``akkudoktoreos`` that name AEOZ code.

    Renames the moved modules of ``MODULE_MAP``, ``import akkudoktoreos``,
    ``from akkudoktoreos import`` and dotted names whose next part is one of ``modules``
    (``akkudoktoreos.core.ems``). Other text, such as a host name
    ``akkudoktoreos.readthedocs.io`` or a path ``src/akkudoktoreos/``, is left for the
    porter to map by meaning.

    Args:
        text: The source text.
        modules: The top-level packages and modules of AEOZ (``aeoz_modules``).

    Returns:
        The text with the references renamed.
    """
    for parent_module, aeoz_module in MODULE_MAP:
        text = re.sub(rf"(?<![\w./-]){re.escape(parent_module)}\b", aeoz_module, text)
    statement = re.compile(r"^(\s*(?:import|from)\s+)akkudoktoreos\b(?!\.)", re.MULTILINE)
    text = statement.sub(r"\1aeoz", text)
    if not modules:
        return text
    names = "|".join(sorted(re.escape(module) for module in modules))
    dotted = re.compile(rf"(?<![\w./-])akkudoktoreos(?=\.(?:{names})\b)")
    return dotted.sub("aeoz", text)


def ruff_version(repo: Path = REPO_ROOT) -> str:
    """Read the ruff version the pre-commit hooks pin.

    Args:
        repo: The AEOZ repository.

    Returns:
        The version, e.g. ``0.16.3``.

    Raises:
        RuntimeError: If ``.pre-commit-config.yaml`` pins no ruff.
    """
    config = (repo / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    match = re.search(r"astral-sh/ruff-pre-commit\s*\n\s*rev:\s*v?([0-9][^\s]*)", config)
    if match is None:
        raise RuntimeError("No ruff-pre-commit revision in .pre-commit-config.yaml")
    return match.group(1)


def ruff_formatter(repo: Path = REPO_ROOT) -> Formatter:
    """Create a formatter that sorts imports and formats Python as the AEOZ hooks do.

    Args:
        repo: The AEOZ repository, whose ruff configuration applies.

    Returns:
        A function of source and AEOZ path that returns the formatted source and raises
        ``FormatError`` if ruff fails, e.g. on a syntax error.
    """
    command = ["uvx", f"ruff@{ruff_version(repo)}"]

    def run(arguments: list[str], source: str, path: str) -> str:
        result = subprocess.run(
            [*command, *arguments, "--stdin-filename", path, "-"],
            cwd=repo,
            input=source,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if result.returncode != 0:
            raise FormatError(f"ruff {arguments[0]} failed on {path}: {result.stderr.strip()}")
        return result.stdout

    def format_python(source: str, path: str) -> str:
        return run(
            ["format"], run(["check", "--select", "I", "--fix", "--exit-zero"], source, path), path
        )

    return format_python


def parent_file(commit: str, path: str, repo: Path) -> Optional[bytes]:
    """Read a file of a commit.

    Args:
        commit: The commit.
        path: The path in the commit.
        repo: The repository that holds the commit.

    Returns:
        The content, or ``None`` if the file does not exist in the commit.
    """
    result = subprocess.run(["git", "show", f"{commit}:{path}"], cwd=repo, capture_output=True)
    return result.stdout if result.returncode == 0 else None


def prepare(
    text: Optional[str], aeoz_path: str, formatter: Optional[Formatter], modules: frozenset[str]
) -> str:
    """Bring one side of the parent commit into the shape of AEOZ code.

    Args:
        text: The parent's file, or ``None`` if it does not exist on this side.
        aeoz_path: The AEOZ path of the file; it selects the ruff configuration.
        formatter: The formatter for Python files, or ``None`` not to format.
        modules: The top-level packages and modules of AEOZ.

    Returns:
        The prepared text, empty for a missing file.

    Raises:
        FormatError: If the formatter fails.
    """
    if text is None:
        return ""
    text = rename_package(text, modules)
    if formatter is not None and aeoz_path.endswith(".py"):
        text = formatter(text, aeoz_path)
    return text


def changed_files(commit: str, paths: Sequence[str], repo: Path) -> list[tuple[str, str, str]]:
    """List the files a commit changes against its first parent.

    Args:
        commit: The commit.
        paths: Keep only files whose old or new path starts with one of these; all if empty.
        repo: The repository that holds the commit.

    Returns:
        ``(status letter, old path, new path)`` per file.
    """
    fields = git("diff", "-z", "--name-status", "-M30", f"{commit}^", commit, cwd=repo).split("\0")
    files = []
    index = 0
    while index < len(fields) - 1:
        status = fields[index][0]
        count = 2 if status in "RC" else 1
        names = fields[index + 1 : index + 1 + count]
        index += 1 + count
        old, new = names[0], names[-1]
        if not paths or any(name.startswith(tuple(paths)) for name in (old, new)):
            files.append((status, old, new))
    return files


def merge(ours: Path, base: str, theirs: str) -> int:
    """Merge into ``ours`` the change from ``base`` to ``theirs`` with ``git merge-file``.

    Args:
        ours: The AEOZ file; it receives the result, with conflict markers on conflicts.
        base: The parent's file before the commit.
        theirs: The parent's file after the commit.

    Returns:
        The number of conflicts.

    Raises:
        RuntimeError: If ``git merge-file`` fails.
    """
    with tempfile.TemporaryDirectory() as directory:
        base_file = Path(directory) / "base"
        theirs_file = Path(directory) / "theirs"
        base_file.write_text(base, encoding="utf-8", newline="")
        theirs_file.write_text(theirs, encoding="utf-8", newline="")
        result = subprocess.run(
            ["git", "merge-file", "-L", "AEOZ", "-L", "parent before", "-L", "parent after"]
            + [str(ours), str(base_file), str(theirs_file)],
            capture_output=True,
        )
    if not 0 <= result.returncode <= 127:
        raise RuntimeError(f"git merge-file failed for {ours}: {result.stderr!r}")
    return result.returncode


def _decode(content: Optional[bytes]) -> Optional[str]:
    """Decode a text file; raises ``UnicodeDecodeError`` for a binary file."""
    return None if content is None else content.decode("utf-8")


def port_commit(
    commit: str,
    paths: Sequence[str] = (),
    repo: Path = REPO_ROOT,
    formatter: Optional[Formatter] = None,
    output: Optional[Path] = None,
) -> list[FileResult]:
    """Port a parent commit into the work tree, or write its mapped patch.

    Args:
        commit: The parent commit, available in ``repo`` (e.g. ``eos/main~2``).
        paths: Keep only files whose parent path starts with one of these.
        repo: The AEOZ repository and work tree.
        formatter: The formatter for Python files, or ``None`` not to format.
        output: Write the patch to this file instead of merging.

    Returns:
        The result per file; with ``output``, the files the patch leaves out or holds
        unformatted.
    """
    modules = aeoz_modules(repo)
    results: list[FileResult] = []
    patch: list[str] = []
    for status, old_path, new_path in changed_files(commit, paths, repo):
        aeoz_path = map_path(new_path)
        aeoz_old_path = map_path(old_path)
        if aeoz_path is None or aeoz_old_path is None:
            results.append(FileResult(new_path, None, "skipped"))
            continue
        try:
            before = _decode(parent_file(f"{commit}^", old_path, repo))
            after = _decode(parent_file(commit, new_path, repo))
        except UnicodeDecodeError:
            results.append(FileResult(new_path, aeoz_path, "binary"))
            continue
        note = ""
        try:
            base = prepare(before, aeoz_path, formatter, modules)
            theirs = prepare(after, aeoz_path, formatter, modules)
        except FormatError as error:
            # Both sides unformatted, so that they still match each other.
            base = prepare(before, aeoz_path, None, modules)
            theirs = prepare(after, aeoz_path, None, modules)
            note = f"{UNFORMATTED_NOTE}: {error}"
        if output is not None:
            patch.extend(_patch(status, aeoz_old_path, aeoz_path, base, theirs))
            if note:
                results.append(FileResult(new_path, aeoz_path, "patched", note=note))
            continue
        result = _port_file(status, new_path, aeoz_path, aeoz_old_path, base, theirs, repo)
        if aeoz_path.startswith(FRAGMENTS_DIR) and result.status in ("added", "merged", "conflict"):
            note = "; ".join(filter(None, [note, FRAGMENT_NOTE]))
        results.append(replace(result, note=note))
    if output is not None:
        output.write_text("".join(patch), encoding="utf-8", newline="")
    return results


def _patch(status: str, old_path: str, new_path: str, base: str, theirs: str) -> list[str]:
    """The git patch of one file, for ``git apply``."""
    lines = [f"diff --git a/{old_path} b/{new_path}\n"]
    if status == "A":
        lines.append("new file mode 100644\n")
    elif status == "D":
        lines.append("deleted file mode 100644\n")
    elif old_path != new_path:
        lines += [f"rename from {old_path}\n", f"rename to {new_path}\n"]
    if base == theirs:
        return lines if len(lines) > 1 else []
    old_name = "/dev/null" if status == "A" else f"a/{old_path}"
    new_name = "/dev/null" if status == "D" else f"b/{new_path}"
    for line in difflib.unified_diff(_lines(base), _lines(theirs), old_name, new_name):
        lines.append(line if line.endswith("\n") else f"{line}\n\\ No newline at end of file\n")
    return lines


def _lines(text: str) -> list[str]:
    r"""Split text after each ``\n`` only, unlike ``str.splitlines``."""
    return [line for line in re.split(r"(?<=\n)", text) if line]


def _port_file(
    status: str,
    parent_path: str,
    aeoz_path: str,
    aeoz_old_path: str,
    base: str,
    theirs: str,
    repo: Path,
) -> FileResult:
    """Port one file of the commit into the work tree."""
    target = repo / aeoz_path
    if status == "D":
        return FileResult(parent_path, aeoz_path, "deleted")
    if status == "A":
        if target.exists():
            return FileResult(parent_path, aeoz_path, "exists")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(theirs, encoding="utf-8", newline="")
        return FileResult(parent_path, aeoz_path, "added")
    source = repo / aeoz_old_path
    if not source.exists():
        return FileResult(parent_path, aeoz_path, "no-home")
    moved = source != target
    if moved:
        if target.exists():
            return FileResult(parent_path, aeoz_path, "exists")
        target.parent.mkdir(parents=True, exist_ok=True)
        source.replace(target)
    if base == theirs:
        return FileResult(parent_path, aeoz_path, "renamed" if moved else "unchanged")
    conflicts = merge(target, base, theirs)
    return FileResult(parent_path, aeoz_path, "conflict" if conflicts else "merged", conflicts)


def report(results: Sequence[FileResult], *, verbose: bool = False) -> str:
    """Describe the results, one line per file.

    Args:
        results: The results of ``port_commit``.

    Returns:
        Lines of result, AEOZ path, the parent path where it differs, and the note.
    """
    if not results:
        return "No parent files changed."
    attention = [
        result
        for result in results
        if result.status in ATTENTION or result.note.startswith(UNFORMATTED_NOTE)
    ]
    counts: dict[str, int] = {}
    for result in results:
        key = "unformatted" if result.note.startswith(UNFORMATTED_NOTE) else result.status
        counts[key] = counts.get(key, 0) + 1
    summary = f"Ported {len(results)} file(s): " + ", ".join(
        f"{count} {status}" for status, count in sorted(counts.items())
    )
    selected = results if verbose else attention
    lines = [summary]
    if not selected:
        return "\n".join(lines)
    if not verbose:
        lines.append("Needs attention (use --verbose for every file):")
    for result in selected:
        status = f"conflict ({result.conflicts})" if result.status == "conflict" else result.status
        line = f"{status:14} {result.aeoz_path or '-'}"
        if result.aeoz_path != result.parent_path:
            line += f"  <- {result.parent_path}"
        if result.note:
            line += f"  ({result.note})"
        lines.append(line)
    return "\n".join(lines)


def exit_code(results: list[FileResult]) -> int:
    """Give the exit code of a port.

    Args:
        results: The result of each file.

    Returns:
        1 if a file needs attention (``ATTENTION``) or was merged unformatted, else 0. The
        note to reword a ported changelog fragment is a reminder only.
    """
    return int(any(r.status in ATTENTION or r.note.startswith(UNFORMATTED_NOTE) for r in results))


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run the command line.

    Args:
        argv: The arguments; ``sys.argv[1:]`` if ``None``.

    Returns:
        The exit code, see ``exit_code``.
    """
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("commit", help="the parent-project commit, e.g. eos/main~3 or a SHA")
    parser.add_argument("paths", nargs="*", help="only files under these parent paths")
    parser.add_argument("--output", type=Path, help="write the patch here instead of merging")
    parser.add_argument("--no-format", action="store_true", help="skip ruff on both sides")
    parser.add_argument("--verbose", action="store_true", help="show the result for every file")
    args = parser.parse_args(argv)
    formatter = None if args.no_format else ruff_formatter()
    results = port_commit(args.commit, args.paths, formatter=formatter, output=args.output)
    if args.output is not None:
        print(f"Patch written to {args.output}")
    if results:
        print(report(results, verbose=args.verbose))
    return exit_code(results)


if __name__ == "__main__":
    sys.exit(main())

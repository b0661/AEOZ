"""Update the library skills from the skills that the installed libraries ship.

A library skill in ``ai/skills/libraries/<name>`` is a copy of the skill a library ships in its
package, e.g. FastAPI's ``fastapi/.agents/skills/fastapi``. The copy follows the version pinned in
``uv.lock``: after a library update, run this script and commit the changed copy. A library skill
the project writes itself, such as MonsterUI's, is not listed here.

Usage:
    Update the copies from the installed libraries::

        uv run python scripts/update_library_skills.py

    Only report differences, without changing files::

        uv run python scripts/update_library_skills.py --check

Exit status:
    0: The copies are up to date, or they were updated.
    1: ``--check`` was given and a copy differs from the skill of its library.
    2: A library is not installed or ships no skill where ``LIBRARY_SKILLS`` expects it.
"""

import argparse
import filecmp
import importlib.util
import shutil
import sys
from pathlib import Path

#: Library skills that are copies: skill name -> (package, skill directory in the package).
LIBRARY_SKILLS: dict[str, tuple[str, str]] = {
    "fastapi": ("fastapi", ".agents/skills/fastapi"),
}
DEFAULT_TARGET_DIR = Path(__file__).resolve().parent.parent / "ai" / "skills" / "libraries"
UPDATE_COMMAND = "uv run python scripts/update_library_skills.py"


def shipped_skill_dir(package: str, skill_path: str) -> Path:
    """The directory of the skill that an installed package ships.

    Args:
        package: Name of the package to import, e.g. ``fastapi``.
        skill_path: Path of the skill directory inside the package.

    Returns:
        The skill directory.

    Raises:
        FileNotFoundError: The package is not installed or ships no such skill.
    """
    spec = importlib.util.find_spec(package)
    if spec is None or spec.origin is None:
        raise FileNotFoundError(f"Package {package} is not installed")
    skill_dir = Path(spec.origin).parent / skill_path
    if not (skill_dir / "SKILL.md").is_file():
        raise FileNotFoundError(f"Package {package} ships no skill in {skill_path}")
    return skill_dir


def differing_files(shipped: Path, copy: Path) -> list[str]:
    """The relative paths of the files that differ between a shipped skill and its copy.

    Args:
        shipped: Skill directory in the package.
        copy: Copy in the repository.

    Returns:
        Sorted paths of changed, added and removed files; empty if the copy is up to date.
    """

    def files(root: Path) -> set[str]:
        if not root.is_dir():
            return set()
        return {
            path.relative_to(root).as_posix()
            for path in root.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        }

    shipped_files, copy_files = files(shipped), files(copy)
    differing = shipped_files ^ copy_files
    differing |= {
        name
        for name in shipped_files & copy_files
        if not filecmp.cmp(shipped / name, copy / name, shallow=False)
    }
    return sorted(differing)


def main(argv: list[str] | None = None, target_dir: Path = DEFAULT_TARGET_DIR) -> int:
    """Check or update every library skill that is a copy.

    Args:
        argv: Command line arguments; default those of the process.
        target_dir: Directory of the library skills.

    Returns:
        The exit status.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only report differences")
    args = parser.parse_args(argv)

    status = 0
    for name, (package, skill_path) in LIBRARY_SKILLS.items():
        try:
            shipped = shipped_skill_dir(package, skill_path)
        except FileNotFoundError as exc:
            print(
                f"{exc}: install the dependencies with 'uv sync --extra dev', or update "
                f"LIBRARY_SKILLS in {Path(__file__).name} if the library moved its skill",
                file=sys.stderr,
            )
            return 2
        copy = target_dir / name
        differing = differing_files(shipped, copy)
        if not differing:
            continue
        if args.check:
            print(f"{copy} differs from {package}: {', '.join(differing)}")
            status = 1
            continue
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(shipped, copy, ignore=shutil.ignore_patterns("__pycache__"))
        print(f"Updated {copy} from {package}")
    return status


if __name__ == "__main__":
    sys.exit(main())

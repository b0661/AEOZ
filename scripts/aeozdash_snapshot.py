#!/usr/bin/env python3
r"""Take and compare snapshots of the rendered AEOZdash pages.

A change that keeps the pages as they are (a refactor) shows it with two snapshots: one of
``main``, taken before the change or on a checkout of ``main``, and one of the branch. A snapshot
holds the HTML of every page and of a request of every action family, with a reachable and an
unreachable AEOZ application, and the route table (``tests/test_aeozdashsnapshot.py``). The
comparison ignores attribute order and the formatting of ``hx-vals``.

Usage::

    uv run --frozen python scripts/aeozdash_snapshot.py take ~/aeozdash-snapshots/main
    uv run --frozen python scripts/aeozdash_snapshot.py take ~/aeozdash-snapshots/branch
    uv run --frozen python scripts/aeozdash_snapshot.py compare ~/aeozdash-snapshots/main \
        ~/aeozdash-snapshots/branch

Keep the snapshots outside the repository. ``compare`` returns 1 if a file differs or is missing.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString, PageElement, Tag

# The repository of this script, and the test that writes a snapshot
REPOSITORY = Path(__file__).resolve().parents[1]
SNAPSHOT_TEST = REPOSITORY / "tests" / "test_aeozdashsnapshot.py"

# Values that differ between two runs or checkouts, replaced by placeholders before comparing
VOLATILE = [
    (re.compile(r"\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d(\.\d+)?([+-]\d\d:\d\d|Z)?"), "<TS>"),
    (re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"), "<UUID>"),
    (re.compile(r'id="[a-z]*-?[0-9a-f]{20,}"'), 'id="<BOKEH>"'),
    (re.compile(r'"(root_)?id":\s*"[^"]+"'), '"id":"<ID>"'),
    (re.compile(r"p\d{4,}"), "p<N>"),
    (re.compile(r"20\d{12}"), "<TAG>"),
    (re.compile(r'"pid":\d+'), '"pid":0'),
    (re.compile(r'(?<=device_id": ")[A-Za-z0-9]{10}'), "<DEV>"),
    (re.compile(r'"[A-Za-z0-9]{10}-(?=[a-z0-9-]+")'), '"<DEV>-'),
    (re.compile(r'"[A-Za-z0-9]{10}\.(?=[a-z_]+")'), '"<DEV>.'),
    (re.compile(r"pytest-\d+/aeozdash-user/[0-9a-f]+"), "<USERDIR>"),
    (re.compile(r"dev[0-9]{16}"), "DEV"),
    (re.compile(r"pytest-[0-9]+"), "PYT"),
]


def take(snapshot_dir: Path) -> int:
    """Write a snapshot of the checked out AEOZdash to a new directory.

    Args:
        snapshot_dir: The directory; replaced if it exists.

    Returns:
        int: The exit code of pytest; 2 if the checkout has no snapshot test.
    """
    if not SNAPSHOT_TEST.exists():
        print(f"{SNAPSHOT_TEST} is missing: this checkout cannot take snapshots", file=sys.stderr)
        return 2
    shutil.rmtree(snapshot_dir, ignore_errors=True)
    command = [sys.executable, "-m", "pytest", str(SNAPSHOT_TEST), "-q", "-p", "no:randomly"]
    command += ["--aeozdash-snapshot", str(snapshot_dir.resolve())]
    return subprocess.run(command, cwd=REPOSITORY, check=False).returncode


def _sorted_items(body: str) -> str:
    """Sort the top-level items of a JS object literal.

    Args:
        body: The literal, e.g. ``{b:2,a:1}``; another text is returned as it is.

    Returns:
        str: The literal with its items sorted, e.g. ``{a:1,b:2}``.
    """
    if not (body.startswith("{") and body.endswith("}")):
        return body
    inner, items, depth, quote, start = body[1:-1], [], 0, None, 0
    for i, ch in enumerate(inner):
        if quote:
            if ch == quote and inner[i - 1] != "\\":
                quote = None
        elif ch in "\"'`":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            items.append(inner[start:i])
            start = i + 1
    items.append(inner[start:])
    return "{" + ",".join(sorted(x for x in items if x)) + "}"


def _hx_vals_normalized(value: str) -> str:
    """Write an ``hx-vals`` value with sorted keys and without formatting.

    Args:
        value: The value of the attribute, JSON or ``js:`` and an object literal.

    Returns:
        str: The value, written the same way for the same keys and values.
    """
    value = value.strip()
    if value.startswith("js:"):
        body = value[3:]
        # A js: value of literals sends the same as the JSON value
        quoted = re.sub(r"([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:", r'\1"\2":', body.strip())
        try:
            return json.dumps(json.loads(quoted), sort_keys=True)
        except ValueError:
            pass
        # Unquoted simple keys, no whitespace (also inside string literals: good enough here)
        body = re.sub(r'"([A-Za-z_][A-Za-z0-9_-]*)"\s*:', r"\1:", body)
        body = re.sub(r"\s+", "", body)
        return "js:" + _sorted_items(body)
    try:
        return json.dumps(json.loads(value), sort_keys=True)
    except ValueError:
        return value


def _volatile_replaced(text: str) -> str:
    """Replace the values in ``VOLATILE`` by their placeholders."""
    for pattern, replacement in VOLATILE:
        text = pattern.sub(replacement, text)
    return text


def _canon(node: PageElement, out: list[str]) -> None:
    """Append one line per tag and text of ``node``, attributes sorted."""
    if isinstance(node, NavigableString):
        text = str(node).strip()
        if text:
            text = re.sub(r'^"[A-Za-z0-9]{10}"$', "RANDOM-ID", text)
            # The number of messages changes with the translation catalogue
            text = re.sub(r"^\d+ of \d+ \(100 %\)$", "ALL MESSAGES", text)
            out.append(re.sub(r"\s+", " ", text))
        return
    if not isinstance(node, Tag):
        return
    attrs = []
    for key, value in sorted(node.attrs.items()):
        value = _volatile_replaced(" ".join(value) if isinstance(value, list) else str(value))
        if key == "hx-vals":
            value = _hx_vals_normalized(value)
        attrs.append(f"{key}={value!r}")
    out.append(f"<{node.name} {' '.join(attrs)}>")
    for child in node.children:
        _canon(child, out)
    out.append(f"</{node.name}>")


def canonical(path: Path) -> list[str]:
    """Return the lines of a snapshot file to compare.

    Args:
        path: A file of a snapshot.

    Returns:
        list[str]: One line per tag and text of an HTML file, else its lines.
    """
    text = _volatile_replaced(path.read_text(encoding="utf-8"))
    if path.suffix != ".html":
        return text.splitlines()
    out: list[str] = []
    _canon(BeautifulSoup(text, "html.parser"), out)
    return out


def compare(old_dir: Path, new_dir: Path) -> int:
    """Print the files of two snapshots that differ, with their first difference.

    Args:
        old_dir: The snapshot to compare with, usually of ``main``.
        new_dir: The snapshot of the change.

    Returns:
        int: 0 if both are the same, 1 if a file differs or is missing.
    """
    differ = 0
    old_files = {p.relative_to(old_dir) for p in old_dir.rglob("*") if p.is_file()}
    new_files = {p.relative_to(new_dir) for p in new_dir.rglob("*") if p.is_file()}
    for name in sorted(old_files ^ new_files):
        print(f"ONLY IN {old_dir if name in old_files else new_dir}: {name}")
        differ += 1
    for name in sorted(old_files & new_files):
        old, new = canonical(old_dir / name), canonical(new_dir / name)
        if old != new:
            differ += 1
            print(f"DIFF {name}")
            for old_line, new_line in zip(old, new):
                if old_line != new_line:
                    print(f"  - {old_line[:300]}")
                    print(f"  + {new_line[:300]}")
                    break
            else:
                print(f"  {len(old)} against {len(new)} lines")
    print(f"{len(old_files | new_files)} files compared, {differ} differ")
    return 1 if differ else 0


def main(argv: list[str] | None = None) -> int:
    """Run the command line.

    Args:
        argv: The arguments; default the ones of the process.

    Returns:
        int: The exit code.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    take_parser = commands.add_parser("take", help="write a snapshot of the checkout")
    take_parser.add_argument("snapshot_dir", type=Path)
    compare_parser = commands.add_parser("compare", help="compare two snapshots")
    compare_parser.add_argument("old_dir", type=Path)
    compare_parser.add_argument("new_dir", type=Path)
    args = parser.parse_args(argv)
    if args.command == "take":
        return take(args.snapshot_dir)
    return compare(args.old_dir, args.new_dir)


if __name__ == "__main__":
    sys.exit(main())

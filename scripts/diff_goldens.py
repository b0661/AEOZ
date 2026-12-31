#!/usr/bin/env python3
"""Compare golden JSON/replay files while tolerating explicitly allowed new keys."""

from __future__ import annotations

import argparse
import difflib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


def _without_additions(value: Any, base: Any, allowed: set[str], prefix: str = "") -> Any:
    """Ignore only new keys, preserving all values already recorded."""
    if isinstance(value, dict) and isinstance(base, dict):
        result = {}
        for key, item in value.items():
            path = f"{prefix}.{key}" if prefix else key
            if key not in base and (key in allowed or path in allowed):
                continue
            result[key] = _without_additions(item, base.get(key), allowed, path)
        return result
    if isinstance(value, list) and isinstance(base, list) and len(value) == len(base):
        return [
            _without_additions(item, old, allowed, f"{prefix}[]")
            for item, old in zip(value, base, strict=True)
        ]
    return value


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _parse_document(raw: str, path: Path) -> Any:
    if path.suffix.lower() == ".jsonl":
        return [
            json.loads(line, object_pairs_hook=_unique_object)
            for line in raw.splitlines()
            if line.strip()
        ]
    return json.loads(raw, object_pairs_hook=_unique_object)


def _insert_defaults(target: dict[str, Any], defaults: dict[str, Any]) -> int:
    """Insert absent leaves under existing object paths."""
    inserted = 0
    for dotted_key, default in defaults.items():
        *parents, leaf = dotted_key.split(".")
        cursor = target
        for part in parents:
            child = cursor.get(part)
            if not isinstance(child, dict):
                raise ValueError(f"Missing object for {dotted_key}")
            cursor = child
        if leaf not in cursor:
            cursor[leaf] = default
            inserted += 1
    return inserted


def _load_git_blob(repo: Path, ref: str, rel_path: str) -> Any:
    raw = subprocess.check_output(
        ["git", "-C", str(repo), "show", f"{ref}:{rel_path}"],
        text=True,
        encoding="utf-8",
    )
    return _parse_document(raw, Path(rel_path))


def main() -> int:
    """Check all documents before applying any requested defaults."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path, help="Golden JSON/replay files to check")
    parser.add_argument(
        "--verbose", action="store_true", help="show per-file success and full diffs"
    )
    parser.add_argument("--repo", type=Path, default=Path("."), help="Repository root")
    parser.add_argument(
        "--base-ref",
        default="HEAD",
        help="Git ref to compare working-tree files against (default: HEAD)",
    )
    parser.add_argument(
        "--allow-key",
        action="append",
        default=[],
        help="Key name or dotted path allowed only as an addition (repeatable)",
    )
    parser.add_argument(
        "--set-default",
        action="append",
        default=[],
        metavar="KEY=JSON_VALUE",
        help="Default to insert when --apply is passed (repeatable)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Insert --set-default values into the working-tree files after checking",
    )
    args = parser.parse_args()

    allowed = set(args.allow_key)
    defaults: dict[str, Any] = {}
    for spec in args.set_default:
        if "=" not in spec:
            parser.error(f"Invalid --set-default (expected KEY=JSON): {spec}")
        key, raw_val = spec.split("=", 1)
        if key not in allowed or not all(key.split(".")):
            parser.error(f"Default needs an explicit --allow-key: {key}")
        try:
            defaults[key] = json.loads(raw_val, object_pairs_hook=_unique_object)
        except ValueError as exc:
            parser.error(str(exc))

    if bool(defaults) != args.apply:
        parser.error("Use --apply and --set-default together")
    pending: dict[Path, tuple[str, int]] = {}
    mismatches = 0
    checked = 0
    for path in args.files:
        full = args.repo / path
        if (
            ".." in path.parts
            or not full.resolve().is_relative_to(args.repo.resolve())
            or full.is_symlink()
        ):
            parser.error(f"Expected a file inside the repository: {path}")
        rel = full.absolute().relative_to(args.repo.absolute()).as_posix()
        try:
            current = _parse_document(full.read_text(encoding="utf-8"), path)
        except (OSError, ValueError) as exc:
            parser.error(f"{rel}: {exc}")

        try:
            baseline = _load_git_blob(args.repo, args.base_ref, rel)
        except subprocess.CalledProcessError:
            print(f"{rel}: <missing at {args.base_ref}>")
            mismatches += 1
            continue

        except ValueError as exc:
            parser.error(f"{args.base_ref}:{rel}: {exc}")

        checked += 1
        filtered = _without_additions(current, baseline, allowed)
        base_txt = json.dumps(baseline, indent=2, sort_keys=True).splitlines()
        curr_txt = json.dumps(filtered, indent=2, sort_keys=True).splitlines()
        if base_txt != curr_txt:
            mismatches += 1
            if args.verbose:
                print(f"--- {args.base_ref}:{rel}")
                print(f"+++ working:{rel} (filtered)")
                for line in difflib.unified_diff(base_txt, curr_txt, lineterm=""):
                    print(line)
            else:
                print(f"{rel}: unexpected change (use --verbose for the diff)")
        elif args.verbose:
            print(f"{rel}: OK (no unexpected changes)")

        if args.apply:
            if (
                path.suffix.lower() != ".json"
                or "replay" in rel.lower()
                or not isinstance(current, dict)
            ):
                parser.error(f"{rel}: only non-replay JSON objects support --apply")
            try:
                count = _insert_defaults(current, defaults)
            except ValueError as exc:
                parser.error(f"{rel}: {exc}")
            if count:
                pending[full] = (json.dumps(current, indent=2) + "\n", count)

    if not mismatches:
        for full, (content, count) in pending.items():
            full.write_text(content, encoding="utf-8")
            if args.verbose:
                print(f"{full}: inserted {count} default key(s)")
    print(f"Checked {checked} file(s): {mismatches} unexpected change(s).")
    if pending and not mismatches:
        print(f"Inserted defaults in {len(pending)} file(s).")
    return 1 if mismatches else 0


if __name__ == "__main__":
    sys.exit(main())

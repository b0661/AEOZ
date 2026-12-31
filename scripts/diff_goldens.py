#!/usr/bin/env python3
"""Compare golden JSON/replay files while tolerating explicitly allowed new keys."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


def _strip_allowed_keys(value: Any, allowed_paths: set[str], prefix: str = "") -> Any:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            full_key = f"{prefix}.{key}" if prefix else str(key)
            if key in allowed_paths or full_key in allowed_paths:
                continue
            out[key] = _strip_allowed_keys(item, allowed_paths, full_key)
        return out
    if isinstance(value, list):
        return [_strip_allowed_keys(item, allowed_paths, f"{prefix}[]") for item in value]
    return value


def _insert_defaults(
    target: Any,
    defaults: dict[str, Any],
    *,
    overwrite: bool = False,
) -> tuple[Any, int]:
    """Insert top-level or dotted-path defaults into dicts without touching unrelated keys."""
    if not isinstance(target, dict):
        return target, 0

    inserted = 0
    out = dict(target)
    for dotted_key, default_val in defaults.items():
        parts = dotted_key.split(".")
        cursor = out
        for part in parts[:-1]:
            if part not in cursor or not isinstance(cursor[part], dict):
                cursor = {}
                break
            cursor = cursor[part]
        leaf = parts[-1]
        if cursor is out and len(parts) > 1:
            continue
        if leaf not in cursor or (overwrite and cursor[leaf] != default_val):
            cursor[leaf] = default_val
            inserted += 1
    return out, inserted


def _load_git_blob(repo: Path, ref: str, rel_path: str) -> Any:
    raw = subprocess.check_output(
        ["git", "-C", str(repo), "show", f"{ref}:{rel_path}"],
        text=True,
        encoding="utf-8",
    )
    return json.loads(raw)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path, help="Golden JSON/replay files to check")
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
        help="Key name or dotted path to ignore during comparison (repeatable)",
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
        defaults[key] = json.loads(raw_val)

    mismatches = 0
    for path in args.files:
        rel = path.as_posix().lstrip("./")
        full = args.repo / rel
        current = json.loads(full.read_text(encoding="utf-8"))

        try:
            baseline = _load_git_blob(args.repo, args.base_ref, rel)
        except subprocess.CalledProcessError:
            print(f"{rel}: <missing at {args.base_ref}>")
            mismatches += 1
            continue

        norm_base = _strip_allowed_keys(baseline, allowed)
        norm_curr = _strip_allowed_keys(current, allowed)

        if norm_base != norm_curr:
            mismatches += 1
            base_txt = json.dumps(norm_base, indent=2, sort_keys=True).splitlines()
            curr_txt = json.dumps(norm_curr, indent=2, sort_keys=True).splitlines()
            import difflib

            print(f"--- {args.base_ref}:{rel} (filtered)")
            print(f"+++ working:{rel} (filtered)")
            for line in difflib.unified_diff(base_txt, curr_txt, lineterm=""):
                print(line)
        else:
            print(f"{rel}: OK (no unexpected changes)")

        if args.apply and defaults:
            updated, count = _insert_defaults(current, defaults)
            if count:
                full.write_text(json.dumps(updated, indent=2) + "\n", encoding="utf-8")
                print(f"{rel}: inserted {count} default key(s)")

    return 1 if mismatches else 0


if __name__ == "__main__":
    sys.exit(main())

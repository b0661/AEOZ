#!/usr/bin/env python3
"""Flag parent-style mocks and fixtures in ported test files (ADR 0019 / ADR 0020)."""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

FLAGGED_TARGETS = {
    "requests",
    "requests.get",
    "requests.post",
    "requests.put",
    "requests.delete",
    "requests.patch",
    "requests.Session",
    "eos_host",
    "eos_port",
    "eosstatus",
    "eos_health",
    "eos_config",
    "eos_plan",
    "eos_solution",
}

FLAGGED_CALL_NAMES = {"requests_mock", "responses"}


def _dotted_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted_name(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def audit_test_file(path: Path) -> list[str]:
    source = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        return [f"{path}:{exc.lineno or 1} [SYNTAX]: {exc.msg}"]

    findings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            callee = _dotted_name(node.func) or ""
            # monkeypatch.setattr(target, "attr", ...) or monkeypatch.setattr("mod.attr", ...)
            if callee.endswith(".setattr") and node.args:
                first = _dotted_name(node.args[0]) or ""
                second = _dotted_name(node.args[1]) if len(node.args) > 1 else None
                combined = (
                    f"{first}.{second}" if second and not first.endswith(f".{second}") else first
                )
                if any(
                    t == first or t == combined or first.startswith(f"{t}.")
                    for t in FLAGGED_TARGETS
                ):
                    findings.append(
                        f"{path}:{node.lineno} [MOCK-PATCH]: setattr on {combined} "
                        "# Prefer aeoz_client_for / aeoz_offline / snapshot fixtures"
                    )
            # unittest.mock.patch("...") / mocker.patch("...")
            elif callee.endswith(".patch") or callee == "patch":
                if node.args:
                    target = _dotted_name(node.args[0]) or ""
                    if any(t in target for t in ("requests", "eosstatus", "eos_host", "eos_port")):
                        findings.append(
                            f"{path}:{node.lineno} [MOCK-PATCH]: patch({target!r}) "
                            "# Prefer aeoz_client_for / aeoz_offline / snapshot fixtures"
                        )
            elif any(callee == name or callee.endswith(f".{name}") for name in FLAGGED_CALL_NAMES):
                findings.append(
                    f"{path}:{node.lineno} [MOCK-LIB]: {callee}() "
                    "# Adapt to AEOZ client/offline fixtures"
                )
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, help="Test files or directories to audit")
    args = parser.parse_args()

    files: list[Path] = []
    for p in args.paths:
        if p.is_dir():
            files.extend(sorted(p.rglob("test_*.py")))
        elif p.is_file():
            files.append(p)

    findings: list[str] = []
    for f in files:
        findings.extend(audit_test_file(f))

    for item in findings:
        print(item)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())

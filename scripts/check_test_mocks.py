#!/usr/bin/env python3
"""Flag parent-style mocks and fixtures in ported test files (ADR 0019 / ADR 0020)."""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path

FLAGGED_TARGETS = {
    "requests",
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
    """Report legacy mock targets or syntax errors in one test file."""
    source = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(source, filename=str(path))
    except SyntaxError as exc:
        return [f"{path}:{exc.lineno or 1} [SYNTAX]: {exc.msg}"]

    findings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for decorator in node.decorator_list:
                if _dotted_name(decorator) == "responses.activate":
                    findings.append(f"{path}:{decorator.lineno} [MOCK-LIB]: @responses.activate")
        if isinstance(node, ast.Call):
            callee = _dotted_name(node.func) or ""
            if callee.split(".")[0] in FLAGGED_CALL_NAMES:
                findings.append(
                    f"{path}:{node.lineno} [MOCK-LIB]: {callee}() "
                    "# Adapt to AEOZ client/offline fixtures"
                )
            elif node.args and (
                callee == "patch" or callee.endswith((".setattr", ".patch", "patch.object"))
            ):
                target = _dotted_name(node.args[0]) or ""
                if (
                    callee.endswith((".setattr", "patch.object"))
                    and len(node.args) > 1
                    and not isinstance(node.args[0], ast.Constant)
                ):
                    attr = _dotted_name(node.args[1])
                    if attr:
                        target = f"{target}.{attr}"
                if FLAGGED_TARGETS.intersection(target.split(".")):
                    findings.append(
                        f"{path}:{node.lineno} [MOCK-PATCH]: {callee}({target!r}) "
                        "# Prefer aeoz_client_for / aeoz_offline / snapshot fixtures"
                    )
    return findings


def main() -> int:
    """Run the requested checks and return a command exit status."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, help="Test files or directories to audit")
    args = parser.parse_args()

    files: list[Path] = []
    for p in args.paths:
        if p.is_dir():
            files.extend(sorted(p.rglob("test_*.py")))
        elif p.is_file():
            files.append(p)
        else:
            parser.error(f"Missing test path: {p}")

    findings: list[str] = []
    for f in files:
        findings.extend(audit_test_file(f))

    for item in findings:
        print(item)
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())

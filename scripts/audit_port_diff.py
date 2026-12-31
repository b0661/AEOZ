#!/usr/bin/env python3
"""Audit a parent-project port diff against AEOZ's deviation checklist and layout rules."""

from __future__ import annotations

import argparse
import ast
import io
import json
import re
import subprocess
import sys
import tokenize
from dataclasses import dataclass
from pathlib import Path

BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
PORTED_FROM_RE = re.compile(r"\b([0-9a-f]{7,40})\b")
LEGACY_DASH_ID = re.compile(r"(?i)eos_?dash")
TRAILER_LINE_RE = re.compile(r"^([A-Za-z][A-Za-z0-9-]*):\s*(\S.*)$")

TRAILER_ORDER: tuple[str, ...] = (
    "Refs:",
    "Ported-from:",
    "Co-authored-by:",
    "Assisted-by:",
)
TRAILER_RANK = {name.lower().rstrip(":"): i for i, name in enumerate(TRAILER_ORDER)}


@dataclass(frozen=True)
class LayoutRoots:
    """Repository-relative roots for path-specific audit rules."""

    pkg_root: str = "src/aeoz"
    dash_root: str = "src/aeoz/applications/aeozdash"
    opt_root: str = "src/aeoz/optimization"

    @property
    def dash_prefix(self) -> str:
        """Return the dashboard directory prefix."""
        return self.dash_root.rstrip("/") + "/"

    @property
    def opt_prefix(self) -> str:
        """Return the optimizer directory prefix."""
        return self.opt_root.rstrip("/") + "/"

    @property
    def dash_html_exclude(self) -> str:
        """Return the permitted HTML import module."""
        return f"{self.dash_prefix}components/html.py"

    @property
    def dash_plot_exclude(self) -> str:
        """Return the permitted plotting import module."""
        return f"{self.dash_prefix}components/plot.py"

    @classmethod
    def load(
        cls, repo: Path, pkg_root: str | None, dash_root: str | None, opt_root: str | None
    ) -> LayoutRoots:
        """Apply explicit overrides to repository settings and defaults."""
        defaults = cls()
        cfg_path = repo / ".aeoz-port-roots.json"
        if cfg_path.exists():
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            defaults = cls(
                pkg_root=data.get("pkg_root", defaults.pkg_root),
                dash_root=data.get("dash_root", defaults.dash_root),
                opt_root=data.get("opt_root", defaults.opt_root),
            )
        return cls(
            pkg_root=pkg_root or defaults.pkg_root,
            dash_root=dash_root or defaults.dash_root,
            opt_root=opt_root or defaults.opt_root,
        )


@dataclass(frozen=True)
class Rule:
    """A pattern and its applicable paths and remediation advice."""

    code: str
    pattern: re.Pattern[str]
    scope: str | None = None  # "dash" | "opt" | None
    exclude_role: str | None = None  # "dash_html" | "dash_plot" | None
    note: str = ""


RULES: tuple[Rule, ...] = (
    Rule("LAYOUT-PKG", re.compile(r"\bakkudoktoreos\b"), note="Use aeoz.<module>"),
    Rule(
        "LAYOUT-ORG",
        re.compile(r"\bakkudoktor(?:-eos|/eos)\b", re.I),
        note="Check prose/attribution vs layout leak",
    ),
    Rule(
        "LAYOUT-ENV",
        re.compile(r"(?<![A-Za-z0-9_])EOS_[A-Z][A-Z0-9_]*(?![a-z])"),
        note="Rename EOS_* to AEOZ_*",
    ),
    Rule(
        "ADR-0016-PORTS",
        re.compile(r"\b850[3-6]\b"),
        note="Map 8503-8506 -> 8603-8606 if ports",
    ),
    Rule(
        "ADR-0019-CLIENT",
        re.compile(r"\b(?:requests|eos_host|eos_port)\b"),
        scope="dash",
        note="Use AeozClient / AeozClientError",
    ),
    Rule(
        "ADR-0020-STATE",
        re.compile(r"\b(?:eosstatus|global)\b"),
        scope="dash",
        note="Use aeoz.snapshot(), VisitorView, or PlanView",
    ),
    Rule(
        "ADR-0022-CFG",
        re.compile(r"\beosdash/"),
        note="Map to AEOZdashSettings / AEOZDASH_CONFIG",
    ),
    Rule(
        "ADR-0025-HTML",
        re.compile(r"\b(?:fasthtml|monsterui)\b"),
        scope="dash",
        exclude_role="dash_html",
        note="Import via components/html.py",
    ),
    Rule(
        "ADR-0026-PLOT",
        re.compile(r"\b(?:bokeh|bokey_apply_theme_to_plot)\b"),
        scope="dash",
        exclude_role="dash_plot",
        note="Route Bokeh through components/plot.py",
    ),
    Rule(
        "HTMX4-ATTR",
        re.compile(r"\bhx_vals\b|hx-on::"),
        scope="dash",
        note="Use action_attrs()/action_vals() and hx-on--*",
    ),
    Rule(
        "ACTION-DISPATCH",
        re.compile(r"\bif\s+action\s*=="),
        scope="dash",
        note="Use dispatch() action table",
    ),
    Rule(
        "ADR-0003-PARAMS",
        re.compile(r"\bfrom\s+aeoz\.devices\b"),
        scope="opt",
        note="Keep device reads out of parameters modules",
    ),
    Rule(
        "SETTINGS-OPT",
        re.compile(r"\bto_[a-z0-9_]+_(?:params|parameters|config)\b"),
        note="Keep optimizer conversion out of settings",
    ),
    Rule(
        "REST-5XX-CAUSE",
        re.compile(r"cause\s*=\s*exc"),
        note="Verify cause=exc is only on 5xx responses",
    ),
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args],
        text=True,
        encoding="utf-8",
        errors="replace",
    ).strip()


def _is_ancestor(repo: Path, older: str, newer: str) -> bool:
    res = subprocess.run(
        ["git", "-C", str(repo), "merge-base", "--is-ancestor", older, newer],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return res.returncode == 0


def _rule_matches_path(rule: Rule, path: str, roots: LayoutRoots) -> bool:
    if rule.scope == "dash" and not path.startswith(roots.dash_prefix):
        return False
    if rule.scope == "opt" and not path.startswith(roots.opt_prefix):
        return False
    if rule.exclude_role == "dash_html" and path == roots.dash_html_exclude:
        return False
    if rule.exclude_role == "dash_plot" and path == roots.dash_plot_exclude:
        return False
    return True


def _audit_line(path: str, body: str, roots: LayoutRoots, hits: list[str]) -> None:
    if "Ported-from:" in body or "Refs:" in body:
        return
    for rule in RULES:
        if not _rule_matches_path(rule, path, roots):
            continue
        if rule.pattern.search(body):
            hits.append(f"{path} [{rule.code}]: {body.strip()}  # {rule.note}")

    if path.endswith(".py") and "dash" in body.lower():
        try:
            for tok in tokenize.generate_tokens(io.StringIO(body).readline):
                if tok.type == tokenize.NAME and LEGACY_DASH_ID.search(tok.string):
                    hits.append(f"{path} [ADR-0017-ID]: {tok.string}  # Use AEOZdash identifier")
        except tokenize.TokenError:
            pass


def _git_diff_output(repo: Path, diff_spec: str) -> str:
    return subprocess.check_output(
        [
            "git",
            "-C",
            str(repo),
            "diff",
            "--unified=0",
            "--no-color",
            "--dst-prefix=b/",
            diff_spec,
            "--",
        ],
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _untracked_files(repo: Path) -> list[str]:
    out = subprocess.check_output(
        ["git", "-C", str(repo), "ls-files", "--others", "--exclude-standard", "-z"],
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return [path for path in out.split("\0") if path]


def audit_diff(
    repo: Path,
    diff_spec: str,
    roots: LayoutRoots,
    include_untracked: bool | None = None,
) -> list[str]:
    """Report checklist hits in added lines and optionally untracked files."""
    diff = _git_diff_output(repo, diff_spec)
    hits: list[str] = []
    cur_file = ""
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            cur_file = line[6:]
            continue
        if not line.startswith("+") or line.startswith("+++"):
            continue
        _audit_line(cur_file, line[1:], roots, hits)

    check_untracked = (".." not in diff_spec) if include_untracked is None else include_untracked
    if check_untracked:
        for rel in _untracked_files(repo):
            fpath = repo / rel
            if fpath.is_symlink() or not fpath.is_file():
                continue
            with fpath.open("rb") as stream:
                if b"\0" in stream.read(8000):
                    continue
            for line in fpath.read_text(encoding="utf-8", errors="replace").splitlines():
                _audit_line(rel, line, roots, hits)
    return hits


def _parse_end_trailers(repo: Path, msg: str) -> list[tuple[str, str]]:
    """Parse only end-of-message trailers via git interpret-trailers, with block fallback."""
    proc = subprocess.run(
        ["git", "-C", str(repo), "interpret-trailers", "--parse"],
        input=msg,
        text=True,
        capture_output=True,
        encoding="utf-8",
    )
    raw = proc.stdout if proc.returncode == 0 else ""
    pairs: list[tuple[str, str]] = []
    if raw.strip():
        for line in raw.splitlines():
            m = TRAILER_LINE_RE.match(line.strip())
            if m:
                pairs.append((m.group(1), m.group(2)))
        return pairs

    # Fallback: last paragraph only (ignores prose mentions earlier in the body).
    paragraphs = [p for p in re.split(r"\r?\n\s*\r?\n", msg.strip()) if p.strip()]
    if not paragraphs:
        return pairs
    for line in paragraphs[-1].splitlines():
        m = TRAILER_LINE_RE.match(line.strip())
        if m:
            pairs.append((m.group(1), m.group(2)))
    return pairs


def check_commit_trailers(repo: Path, rev: str) -> list[str]:
    """Report missing port attribution or incorrect trailer order."""
    msg = subprocess.check_output(
        ["git", "-C", str(repo), "log", "-1", "--format=%B", rev],
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    trailers = _parse_end_trailers(repo, msg)
    present_keys = [k for k, _ in trailers]
    issues: list[str] = []

    if not any(k.lower() == "ported-from" for k in present_keys):
        issues.append(f"{rev[:12]}: missing Ported-from: trailer")

    ranks: list[int] = []
    for k in present_keys:
        rank = TRAILER_RANK.get(k.lower())
        if rank is not None:
            ranks.append(rank)
    if ranks != sorted(ranks):
        issues.append(f"{rev[:12]}: trailers out of order (expected {' -> '.join(TRAILER_ORDER)})")
    return issues


def check_trailers(repo: Path, rev_or_range: str) -> list[str]:
    """Check one commit or every commit in a revision range."""
    if ".." in rev_or_range:
        revs_out = _git(repo, "rev-list", "--reverse", rev_or_range)
        revs = [r for r in revs_out.splitlines() if r.strip()]
    else:
        revs = [rev_or_range]

    issues: list[str] = []
    for rev in revs:
        issues.extend(check_commit_trailers(repo, rev))
    return issues


def symbol_index(repo: Path, root: str) -> dict[str, list[str]]:
    """Index top-level definitions by name under the given root."""
    index: dict[str, list[str]] = {}
    base = repo / root
    if not base.exists():
        return index
    for py in sorted(base.rglob("*.py")):
        try:
            tree = ast.parse(py.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        rel = py.relative_to(repo).as_posix()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                index.setdefault(node.name, []).append(rel)
    return index


def find_baseline(repo: Path, branch: str, pinned_head: str, pr_number: int | None = None) -> dict:
    """Find the newest recorded parent commit and verify its ancestry."""
    if not BRANCH_RE.match(branch):
        raise ValueError(f"Unsafe branch name: {branch!r}")

    needle = f"Synced Akkudoktor-EOS/EOS `{branch}`"
    candidates: list[tuple[str, str]] = []
    search_paths = sorted((repo / "changelog.d").glob("*.sync.md"))
    changelog = repo / "CHANGELOG.md"
    if changelog.exists():
        search_paths.append(changelog)

    for path in search_paths:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if needle in line:
                m = re.search(r"\bto\s+`?([0-9a-f]{7,40})`?", line)
                if m:
                    candidates.append((m.group(1), path.relative_to(repo).as_posix()))

    source = None
    baseline = None

    if candidates:
        shas = [sha for sha, _ in candidates]
        baseline = (
            pinned_head
            if pinned_head in shas
            else next(
                (
                    sha
                    for sha in shas
                    if all(other == sha or _is_ancestor(repo, other, sha) for other in shas)
                ),
                None,
            )
        )
        source = "sync-record"
    elif pr_number is not None:
        out = _git(
            repo,
            "log",
            "origin/main",
            f"--grep=Ported-from: Akkudoktor-EOS/EOS#{pr_number} ",
            "--format=%(trailers:key=Ported-from,valueonly)",
        )
        trailers = [
            m.group(1)
            for line in out.splitlines()
            if line.startswith(f"Akkudoktor-EOS/EOS#{pr_number} ")
            for m in PORTED_FROM_RE.finditer(line)
        ]
        if trailers:
            topo = _git(repo, "rev-list", "--topo-order", pinned_head).splitlines()
            trailer_set = set(trailers)
            ranked = [sha for sha in topo if sha in trailer_set]
            baseline = ranked[0] if ranked else None
            source = "ported-from-trailer"

    is_ancestor = bool(baseline and _is_ancestor(repo, baseline, pinned_head))
    return {
        "branch": branch,
        "pinned_head": pinned_head,
        "baseline": baseline,
        "source": source,
        "is_ancestor": is_ancestor,
        "candidates": candidates,
    }


def reconcile_sync(repo: Path, base_ref: str = "origin/main") -> dict:
    """List local commits and repeated parent attributions."""
    raw = _git(
        repo,
        "log",
        f"{base_ref}..HEAD",
        "--format=%H%x09%s%x09%(trailers:key=Ported-from,valueonly,separator=%x2C%x20)",
    )
    commits = []
    seen_parents: list[str] = []
    duplicates: list[str] = []

    for line in raw.splitlines():
        if not line.strip():
            continue
        sha, subject, *rest = line.split("\t")
        trailer_val = rest[0] if rest else ""
        parents = [m.group(1) for m in PORTED_FROM_RE.finditer(trailer_val)]
        for p in parents:
            if p in seen_parents:
                duplicates.append(p)
            seen_parents.append(p)
        commits.append({"commit": sha, "subject": subject, "ported_from": parents})

    return {
        "range": f"{base_ref}..HEAD",
        "commit_count": len(commits),
        "commits": commits,
        "duplicate_ported_from": duplicates,
    }


def _add_root_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--pkg-root", default=None)
    parser.add_argument("--dash-root", default=None)
    parser.add_argument("--opt-root", default=None)


def main() -> int:
    """Run the requested checks and return a command exit status."""
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_diff = sub.add_parser(
        "diff",
        help="Audit added lines in a working-tree diff (HEAD) or commit range (<base>..<head>)",
    )
    p_diff.add_argument("range", nargs="?", default="HEAD")
    p_diff.add_argument(
        "--include-untracked",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Scan untracked files (default: true for single-ref working-tree audits)",
    )
    _add_root_flags(p_diff)

    p_trailers = sub.add_parser(
        "trailers",
        help="Validate commit trailer presence and order for a rev or <base>..HEAD range",
    )
    p_trailers.add_argument("rev", nargs="?", default="HEAD")
    p_trailers.add_argument("--repo", type=Path, default=Path("."))

    p_syms = sub.add_parser("symbols", help="Map symbol names to current AEOZ files")
    p_syms.add_argument("names", nargs="+")
    p_syms.add_argument("--root", default="src/aeoz/applications/aeozdash")
    p_syms.add_argument("--repo", type=Path, default=Path("."))

    p_base = sub.add_parser("baseline", help="Resolve sync baseline and verify ancestry")
    p_base.add_argument("--branch", required=True)
    p_base.add_argument("--pinned-head", required=True)
    p_base.add_argument("--pr", type=int, default=None)
    p_base.add_argument("--repo", type=Path, default=Path("."))

    p_rec = sub.add_parser("reconcile", help="List branch Ported-from trailers and duplicates")
    p_rec.add_argument("--base-ref", default="origin/main")
    p_rec.add_argument("--repo", type=Path, default=Path("."))

    args = parser.parse_args()

    if args.cmd == "diff":
        roots = LayoutRoots.load(args.repo, args.pkg_root, args.dash_root, args.opt_root)
        hits = audit_diff(args.repo, args.range, roots, args.include_untracked)
        for h in hits:
            print(h)
        return 1 if hits else 0

    if args.cmd == "trailers":
        issues = check_trailers(args.repo, args.rev)
        for i in issues:
            print(i)
        return 1 if issues else 0

    if args.cmd == "baseline":
        info = find_baseline(args.repo, args.branch, args.pinned_head, args.pr)
        print(json.dumps(info, indent=2))
        return 0 if (info["baseline"] and info["is_ancestor"]) else 1

    if args.cmd == "reconcile":
        info = reconcile_sync(args.repo, args.base_ref)
        print(json.dumps(info, indent=2))
        return 1 if info["duplicate_ported_from"] else 0

    index = symbol_index(args.repo, args.root)
    for name in args.names:
        matches = index.get(name, [])
        print(f"{name}: {', '.join(matches) if matches else '<not found>'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

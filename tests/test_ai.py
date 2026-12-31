"""Tests for the AI agent development support in ``ai/``."""

import json
import os
import re
import stat
import subprocess
import sys
import time
import warnings
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

import git
import pytest

DIR_PROJECT_ROOT = Path(__file__).parent.parent
if str(DIR_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(DIR_PROJECT_ROOT))

from scripts import audit_port_diff  # noqa: E402
from scripts import check_test_mocks  # noqa: E402
from scripts import diff_goldens  # noqa: E402
from scripts import check_pr_self_review as self_review_check  # noqa: E402
from scripts import update_library_skills as library_skills  # noqa: E402
from scripts import update_mattpocock_skills as skills_updater  # noqa: E402


class KeyValueCache(Protocol):
    """The part of ``pytest.Cache`` used here."""

    def get(self, key: str, default: Any) -> Any:
        """Return the cached value for a key, or ``default``."""
        ...

    def set(self, key: str, value: object) -> None:
        """Store a JSON-serializable value for a key."""
        ...


# Upstream blob hashes of each vendored skill collection, keyed by collection name.
UpstreamHashes = dict[str, skills_updater.SkillHashes]


class TestMattpocockSkills:
    """Vendored mattpocock skill collections in ``ai/skills/<collection>``."""

    # Key and time to live of the upstream hashes in the pytest cache.
    UPSTREAM_CACHE_KEY = "ai/mattpocock-skills/upstream-hashes-by-collection"
    UPSTREAM_CACHE_TTL_SECONDS = 24 * 60 * 60

    # Files of the fake upstream repository, by repository path.
    UPSTREAM_FILES = {
        "LICENSE": b"MIT",
        "README.md": b"readme",
        "skills/engineering/tdd/SKILL.md": b"tdd",
        "skills/engineering/wizard/template.sh": b"#!/bin/sh\n",
        "skills/productivity/grilling/SKILL.md": b"grilling",
    }
    # The vendored subsets, by collection and path in the local skills directory.
    VENDORED_FILES = {
        "engineering": {
            "LICENSE": b"MIT",
            "tdd/SKILL.md": b"tdd",
            "wizard/template.sh": b"#!/bin/sh\n",
        },
        "productivity": {
            "LICENSE": b"MIT",
            "grilling/SKILL.md": b"grilling",
        },
    }

    @staticmethod
    def read_files(directory: Path) -> dict[str, bytes]:
        """Return all files below a directory, keyed by relative POSIX path."""
        return {
            path.relative_to(directory).as_posix(): path.read_bytes()
            for path in directory.rglob("*")
            if path.is_file()
        }

    @staticmethod
    def fetch_upstream_hashes() -> UpstreamHashes:
        """Fetch the upstream hashes of every collection from the default upstream repository."""
        with skills_updater.upstream_clone() as repo:
            return {
                collection: skills_updater.upstream_hashes(repo, collection)
                for collection in skills_updater.SKILL_COLLECTIONS
            }

    @classmethod
    def cached_upstream_hashes(
        cls,
        cache: KeyValueCache,
        fetch: Callable[[], UpstreamHashes],
        now: float,
    ) -> UpstreamHashes:
        """Return the upstream hashes, fetched at most once per time to live.

        Args:
            cache: Cache that keeps the hashes between test runs, usually the
                pytest cache.
            fetch: Fetches the upstream hashes.
            now: Current time in seconds since the epoch.

        Returns:
            The cached hashes if they are younger than the time to live and
            were fetched from the same upstream, otherwise freshly fetched ones.

        Raises:
            UpstreamSkillsError: If the hashes must be fetched and that fails.
                Nothing is cached then.
        """
        upstream = f"{skills_updater.UPSTREAM_URL}@{skills_updater.UPSTREAM_DEFAULT_REF}"
        entry = cache.get(cls.UPSTREAM_CACHE_KEY, None)
        if (
            isinstance(entry, dict)
            and entry.get("upstream") == upstream
            and isinstance(entry.get("fetched_at"), (int, float))
            and 0 <= now - entry["fetched_at"] < cls.UPSTREAM_CACHE_TTL_SECONDS
            and isinstance(entry.get("hashes"), dict)
        ):
            return entry["hashes"]

        hashes = fetch()
        cache.set(
            cls.UPSTREAM_CACHE_KEY, {"upstream": upstream, "fetched_at": now, "hashes": hashes}
        )
        return hashes

    @pytest.fixture
    def memory_cache(self) -> KeyValueCache:
        """Return an in-memory stand-in for the pytest cache."""

        class MemoryCache(dict[str, Any]):
            def set(self, key: str, value: object) -> None:
                self[key] = value

        return MemoryCache()

    @pytest.fixture
    def skills_root(self, tmp_path: Path) -> Path:
        """Return a not yet existing local directory of the skill collections.

        A subdirectory keeps the files other fixtures put into ``tmp_path``
        (e.g. the EOS configuration) out of the skill files.
        """
        return tmp_path / "skills"

    @pytest.fixture
    def upstream_url(self, tmp_path: Path) -> str:
        """Create a local upstream repository and return its ``file://`` URL."""
        repo_dir = tmp_path / "upstream"
        repo = git.Repo.init(repo_dir, initial_branch="main")
        with repo.config_writer() as config:
            config.set_value("uploadpack", "allowFilter", "true")
        for repo_path, content in self.UPSTREAM_FILES.items():
            path = repo_dir / repo_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            if path.suffix == ".sh":
                path.chmod(0o755)
        repo.index.add(list(self.UPSTREAM_FILES))
        actor = git.Actor("Upstream", "upstream@example.com")
        repo.index.commit("Add skills", author=actor, committer=actor)
        repo.close()
        return repo_dir.as_uri()

    def test_skills_match_upstream(self, pytestconfig: pytest.Config) -> None:
        """Warn if the vendored skills differ from the upstream repository.

        Compares git blob hashes from a blobless clone; no skill files are
        downloaded. The upstream hashes are kept in the pytest cache and
        fetched at most once a day; ``pytest --cache-clear`` forces a fetch.
        """
        if pytestconfig.cache is None:
            pytest.skip("Needs the pytest cache provider")
        try:
            upstream = self.cached_upstream_hashes(
                pytestconfig.cache, self.fetch_upstream_hashes, time.time()
            )
        except skills_updater.UpstreamSkillsError as exc:
            pytest.skip(f"Upstream skills not reachable: {exc}")

        for collection in skills_updater.SKILL_COLLECTIONS:
            local = skills_updater.local_hashes(skills_updater.DEFAULT_SKILLS_ROOT / collection)
            diff = skills_updater.diff_skills(local, upstream.get(collection, {}))
            if not diff.is_empty():
                warnings.warn(
                    f"ai/skills/{collection} differs from {skills_updater.UPSTREAM_REPOSITORY}"
                    f"@{skills_updater.UPSTREAM_DEFAULT_REF}:\n{diff.summary()}\n"
                    f"Run '{skills_updater.UPDATE_COMMAND}' to update.",
                    UserWarning,
                    stacklevel=1,
                )

    def test_cached_upstream_hashes(self, memory_cache: KeyValueCache) -> None:
        """Upstream hashes are fetched once per time to live and reused in between."""
        fetched: list[UpstreamHashes] = []

        def fetch() -> UpstreamHashes:
            fetched.append({"engineering": {"LICENSE": f"hash{len(fetched)}"}})
            return fetched[-1]

        ttl = self.UPSTREAM_CACHE_TTL_SECONDS
        first = {"engineering": {"LICENSE": "hash0"}}
        assert self.cached_upstream_hashes(memory_cache, fetch, 1000.0) == first
        assert self.cached_upstream_hashes(memory_cache, fetch, 1000.0 + ttl - 1) == first
        assert len(fetched) == 1

        assert self.cached_upstream_hashes(memory_cache, fetch, 1000.0 + ttl) == {
            "engineering": {"LICENSE": "hash1"}
        }
        assert len(fetched) == 2

    @pytest.mark.parametrize(
        "entry",
        [
            {"upstream": "https://example.com/other.git@main", "fetched_at": 1000.0},
            {"fetched_at": 2000.0},  # from the future
            {"fetched_at": "yesterday"},
            "garbage",
        ],
    )
    def test_cached_upstream_hashes_refetches_unusable_entry(
        self, memory_cache: KeyValueCache, entry: Any
    ) -> None:
        """Entries of another upstream, with a bad timestamp or malformed are not used."""
        upstream = f"{skills_updater.UPSTREAM_URL}@{skills_updater.UPSTREAM_DEFAULT_REF}"
        if isinstance(entry, dict):
            entry = {"upstream": upstream, "hashes": {"engineering": {"LICENSE": "stale"}}, **entry}
        memory_cache.set(self.UPSTREAM_CACHE_KEY, entry)
        fresh = {"engineering": {"LICENSE": "fresh"}}

        hashes = self.cached_upstream_hashes(memory_cache, lambda: fresh, 1000.0)

        assert hashes == fresh
        assert memory_cache.get(self.UPSTREAM_CACHE_KEY, None)["hashes"] == hashes

    def test_cached_upstream_hashes_does_not_cache_errors(
        self, memory_cache: KeyValueCache
    ) -> None:
        """A failed fetch is raised and leaves the cache empty, so the next run retries."""

        def fail() -> UpstreamHashes:
            raise skills_updater.UpstreamSkillsError("offline")

        with pytest.raises(skills_updater.UpstreamSkillsError):
            self.cached_upstream_hashes(memory_cache, fail, 1000.0)
        assert memory_cache.get(self.UPSTREAM_CACHE_KEY, None) is None

    @pytest.mark.parametrize("collection", ["engineering", "productivity"])
    def test_upstream_hashes_match_local_hashes(
        self, upstream_url: str, skills_root: Path, collection: str
    ) -> None:
        """Hashes from the upstream trees equal the hashes of the same local files."""
        skills_dir = skills_root / collection
        for relative_path, content in self.VENDORED_FILES[collection].items():
            (skills_dir / relative_path).parent.mkdir(parents=True, exist_ok=True)
            (skills_dir / relative_path).write_bytes(content)

        with skills_updater.upstream_clone(upstream_url) as repo:
            upstream = skills_updater.upstream_hashes(repo, collection)

        assert upstream == skills_updater.local_hashes(skills_dir)
        assert set(upstream) == set(self.VENDORED_FILES[collection])

    def test_upstream_clone_turns_off_the_windows_defaults(self, upstream_url: str) -> None:
        """Git for Windows would not see fetched contents and would write CRLF line endings."""
        with skills_updater.upstream_clone(upstream_url) as repo:
            with repo.config_reader("repository") as config:
                assert config.get_value("core", "fscache") is False
                assert config.get_value("core", "autocrlf") is False

    def test_upstream_clone_unknown_ref(self, upstream_url: str) -> None:
        """An unknown branch or tag is reported as upstream error."""
        with pytest.raises(skills_updater.UpstreamSkillsError, match="Cannot clone"):
            with skills_updater.upstream_clone(upstream_url, "no-such-branch"):
                pass

    def test_local_hashes_missing_directory(self, skills_root: Path) -> None:
        """A missing local directory has no files."""
        assert skills_updater.local_hashes(skills_root / "engineering") == {}

    def test_diff_skills(self) -> None:
        """Added, removed and changed files are reported sorted by path."""
        local = {"same.md": "1", "changed.md": "2", "removed.md": "3"}
        upstream = {"same.md": "1", "changed.md": "4", "added.md": "5"}

        diff = skills_updater.diff_skills(local, upstream)

        assert diff == skills_updater.SkillsDiff(
            added=["added.md"], removed=["removed.md"], changed=["changed.md"]
        )
        assert not diff.is_empty()
        assert skills_updater.diff_skills(upstream, upstream).is_empty()

    def test_main_check_reports_difference(
        self,
        upstream_url: str,
        skills_root: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """``--check`` exits with 1 and neither fetches nor writes files."""

        def fail_update(*args: object) -> None:
            raise AssertionError("--check must not update")

        monkeypatch.setattr(skills_updater, "update_skills", fail_update)

        status = skills_updater.main(
            ["--check", "--url", upstream_url, "--skills-root", str(skills_root)]
        )

        assert status == 1
        assert not skills_root.exists()
        assert skills_updater.UPDATE_COMMAND in capsys.readouterr().out

    def test_main_updates(self, upstream_url: str, skills_root: Path) -> None:
        """An update makes every local collection identical to upstream, also a missing one."""
        skills_dir = skills_root / "engineering"
        (skills_dir / "stale").mkdir(parents=True)
        (skills_dir / "stale" / "SKILL.md").write_bytes(b"stale")
        (skills_dir / "LICENSE").write_bytes(b"old license")
        args = ["--url", upstream_url, "--skills-root", str(skills_root)]

        assert skills_updater.main(args) == 0

        for collection, files in self.VENDORED_FILES.items():
            assert self.read_files(skills_root / collection) == files
        assert not (skills_dir / "stale").exists()
        if os.name != "nt":  # Windows has no executable bit.
            assert (skills_dir / "wizard" / "template.sh").stat().st_mode & stat.S_IXUSR
        assert skills_updater.main(["--check", *args]) == 0

    def test_main_upstream_error(self, tmp_path: Path, skills_root: Path) -> None:
        """An unreachable upstream exits with 2."""
        missing_url = (tmp_path / "missing").as_uri()

        assert skills_updater.main(["--url", missing_url, "--skills-root", str(skills_root)]) == 2


class TestLibrarySkills:
    """The library skills in ``ai/skills/libraries`` follow the libraries of ``uv.lock``."""

    def test_copies_match_the_skills_the_libraries_ship(self) -> None:
        """A copy changes with its library: a library update must update the copy too."""
        for name, (package, skill_path) in library_skills.LIBRARY_SKILLS.items():
            shipped = library_skills.shipped_skill_dir(package, skill_path)
            differing = library_skills.differing_files(
                shipped, library_skills.DEFAULT_TARGET_DIR / name
            )
            assert differing == [], (
                f"ai/skills/libraries/{name} differs from the skill of {package}: "
                f"{', '.join(differing)}. Run '{library_skills.UPDATE_COMMAND}'."
            )

    def test_update_replaces_a_stale_copy(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The update makes a stale copy equal to the shipped skill; --check then passes.

        A library that ships no skill where expected ends the run with status 2 and a hint.
        """
        stale = tmp_path / "fastapi"
        (stale / "references").mkdir(parents=True)
        (stale / "SKILL.md").write_text("old", encoding="utf-8")
        (stale / "references" / "gone.md").write_text("old", encoding="utf-8")
        assert library_skills.main(["--check"], target_dir=tmp_path) == 1
        assert library_skills.main([], target_dir=tmp_path) == 0
        assert not (stale / "references" / "gone.md").exists()
        assert library_skills.main(["--check"], target_dir=tmp_path) == 0

        monkeypatch.setitem(library_skills.LIBRARY_SKILLS, "fastapi", ("fastapi", "no/skill"))
        assert library_skills.main(["--check"], target_dir=tmp_path) == 2
        assert "ships no skill in no/skill" in capsys.readouterr().err

    def test_monsterui_skill_names_the_pinned_version(self) -> None:
        """MonsterUI ships no skill; the project's own names the version its facts are checked against."""
        pin = re.search(
            r'"monsterui==([^"]+)"', (DIR_PROJECT_ROOT / "pyproject.toml").read_text("utf-8")
        )
        assert pin is not None
        skill = (DIR_PROJECT_ROOT / "ai/skills/libraries/monsterui/SKILL.md").read_text("utf-8")
        assert f"checked against MonsterUI {pin.group(1)} " in skill


class TestPrSelfReviewCheck:
    """CI check of the self-review declaration in ``scripts/check_pr_self_review.py``."""

    HEAD_SHA = "0123456789abcdef0123456789abcdef01234567"
    OTHER_SHA = "fedcba9876543210fedcba9876543210fedcba98"
    AGENT_COMMIT = "feat: add x\n\nAssisted-by: Claude Code (claude-opus-5-5)\n"
    CLAUDE_COMMIT = "fix: y\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n"
    HUMAN_COMMIT = "fix: z\n\nCo-Authored-By: Jane Doe <jane@example.com>\n"

    @classmethod
    def body(cls, ticked: bool = True, review: str | None = None) -> str:
        """Return a pull request body following the template."""
        box = "x" if ticked else " "
        if review is None:
            review = (
                f"Reviewed: {cls.HEAD_SHA}\n"
                "Base: main\n"
                "Standards: 0 hard, 2 judgement\n"
                "Spec: 1 open (source: .scratch/chore/ai_qa/plan.md)\n"
                "Bug review: 2 rounds, 1 fixed, 0 unproven\n\n"
                "- judgement: possible Feature Envy, left as is\n"
            )
        return (
            "## Summary\n\nSomething.\n\n"
            f"- [{box}] AI-assisted (an agent wrote or co-wrote part of this PR)\n"
            "- [x] I reviewed the complete diff myself (author review)\n\n"
            "<!-- The agent fills in the section below. -->\n"
            f"## Self-review\n\n{review}"
        )

    def check(
        self, body: str, commits: list[str], title: str = "feat: x", author: str = "someone"
    ) -> self_review_check.CheckResult:
        """Run the check for the head SHA."""
        return self_review_check.check_pull_request(body, commits, self.HEAD_SHA, title, author)

    def test_not_agent_assisted_passes(self) -> None:
        """Human-only commits and an unticked box need no self-review."""
        result = self.check("## Summary\n\n- [ ] AI-assisted\n", [self.HUMAN_COMMIT])

        assert not result.agent_assisted
        assert result.passed

    @pytest.mark.parametrize("commit", [AGENT_COMMIT, CLAUDE_COMMIT])
    def test_complete_self_review_passes(self, commit: str) -> None:
        """A ticked box and a fresh, complete self-review pass, open findings included."""
        result = self.check(self.body(), [self.HUMAN_COMMIT, commit])

        assert result.agent_assisted
        assert result.errors == []

    def test_ticked_box_without_trailer_needs_self_review(self) -> None:
        """A ticked box alone makes the pull request agent-assisted."""
        result = self.check(self.body(review="nothing\n").replace("## Self-review", "## Notes"), [])

        assert result.agent_assisted
        assert result.errors == ["The pull request body has no '## Self-review' section."]

    def test_trailer_without_ticked_box_is_noted(self) -> None:
        """An agent trailer with an unticked box passes with a note."""
        result = self.check(self.body(ticked=False), [self.AGENT_COMMIT])

        assert result.passed
        assert len(result.notes) == 1
        assert "box" in result.notes[0]

    @pytest.mark.parametrize(
        "marker",
        [
            "Assisted-by: OpenCode (qwen3-coder)",
            "🤖 Generated with [Claude Code](https://claude.com/claude-code)",
        ],
    )
    def test_body_marker_makes_agent_assisted(self, marker: str) -> None:
        """An agent marker in the body counts; an unticked box is noted."""
        ticked = self.check(self.body() + f"\n{marker}\n", [self.HUMAN_COMMIT])
        unticked = self.check(self.body(ticked=False) + f"\n{marker}\n", [self.HUMAN_COMMIT])

        assert ticked.agent_assisted
        assert ticked.errors == []
        assert ticked.notes == []
        assert unticked.agent_assisted
        assert unticked.passed
        assert len(unticked.notes) == 1
        assert "agent marker" in unticked.notes[0]

    def test_marker_without_section_fails(self) -> None:
        """An agent marker makes the section with the SHA required, ticked box or not."""
        body = "- [ ] AI-assisted\n\nAssisted-by: OpenCode (qwen3-coder)\n"

        result = self.check(body, [self.HUMAN_COMMIT])

        assert "The pull request body has no '## Self-review' section." in result.errors

    def test_body_marker_in_html_comment_does_not_count(self) -> None:
        """A marker inside a template comment is not a signal."""
        body = "- [ ] AI-assisted\n<!-- e.g. Assisted-by: Claude Code (claude-opus-5-5) -->\n"

        result = self.check(body, [self.HUMAN_COMMIT])

        assert not result.agent_assisted

    def test_stale_self_review_fails(self) -> None:
        """A self-review for another commit than the head fails."""
        body = self.body().replace(self.HEAD_SHA, self.OTHER_SHA)

        result = self.check(body, [self.AGENT_COMMIT])

        assert len(result.errors) == 1
        assert self.OTHER_SHA in result.errors[0]
        assert self.HEAD_SHA in result.errors[0]

    def test_abbreviated_sha_fails(self) -> None:
        """An abbreviated SHA is rejected, even if it is a prefix of the head."""
        body = self.body().replace(self.HEAD_SHA, self.HEAD_SHA[:12])

        result = self.check(body, [self.AGENT_COMMIT])

        assert len(result.errors) == 1
        assert "full 40-character" in result.errors[0]

    def test_missing_sha_fails(self) -> None:
        """A section without the Reviewed line fails; missing optional lines are not reported."""
        result = self.check(self.body(review="- looks fine\n"), [self.AGENT_COMMIT])

        assert result.errors == ["The self-review has no 'Reviewed: <sha>' line."]
        assert result.notes == []

    def test_only_sha_passes(self) -> None:
        """The Reviewed line alone is enough to pass."""
        result = self.check(self.body(review=f"Reviewed: {self.HEAD_SHA}\n"), [self.AGENT_COMMIT])

        assert result.passed
        assert result.notes == []

    def test_uppercase_sha_fails(self) -> None:
        """A full SHA in uppercase is malformed."""
        body = self.body().replace(self.HEAD_SHA, self.HEAD_SHA.upper())

        result = self.check(body, [self.AGENT_COMMIT])

        assert len(result.errors) == 1
        assert "lowercase" in result.errors[0]

    @pytest.mark.parametrize(
        ("good", "bad", "key"),
        [
            ("Standards: 0 hard, 2 judgement", "Standards: two hard, 2 judgement", "Standards:"),
            ("Standards: 0 hard, 2 judgement", "Standards: 0 hard", "Standards:"),
            (
                "Spec: 1 open (source: .scratch/chore/ai_qa/plan.md)",
                "Spec: 1 open (source: )",
                "Spec:",
            ),
            ("Spec: 1 open (source: .scratch/chore/ai_qa/plan.md)", "Spec: 1 open", "Spec:"),
            ("Base: main", "Base:", "Base:"),
            ("Bug review: 2 rounds, 1 fixed", "Bug review: two rounds, 1 fixed", "Bug review:"),
            ("1 fixed, 0 unproven", "1 fixed", "Bug review:"),
        ],
        ids=[
            "standards-word",
            "standards-short",
            "spec-empty-source",
            "spec-no-source",
            "base",
            "bug-review-word",
            "bug-review-short",
        ],
    )
    def test_malformed_optional_lines_are_noted(self, good: str, bad: str, key: str) -> None:
        """A present but malformed optional line passes with a note."""
        body = self.body()
        assert good in body

        result = self.check(body.replace(good, bad), [self.AGENT_COMMIT])

        assert result.passed
        assert len(result.notes) == 1
        assert f"'{key}" in result.notes[0]

    def test_section_inside_html_comment_does_not_count(self) -> None:
        """An example section in a template comment is not a declaration."""
        body = self.body().replace("## Self-review", "<!--\n## Self-review") + "-->\n"

        result = self.check(body, [self.AGENT_COMMIT])

        assert result.errors == ["The pull request body has no '## Self-review' section."]

    def test_section_ends_at_next_heading(self) -> None:
        """Fields after the next heading do not belong to the self-review."""
        body = self.body(review=f"Reviewed: {self.HEAD_SHA}\n\n## Other\n\nBase: main\n")

        result = self.check(body, [self.AGENT_COMMIT])

        assert result.passed
        assert result.notes == []

    def test_windows_line_endings_pass(self) -> None:
        """A body and commits saved with CRLF line endings are checked like LF ones."""
        body = self.body().replace("\n", "\r\n")
        commit = self.AGENT_COMMIT.replace("\n", "\r\n")

        result = self.check(body, [commit])

        assert result.agent_assisted
        assert result.errors == []
        assert result.notes == []

    def test_report_lists_notes(self) -> None:
        """Notes appear in the report of a passing and of a failing check."""
        passing = self.check(self.body(ticked=False), [self.AGENT_COMMIT])
        failing = self.check(
            self.body(ticked=False).replace(self.HEAD_SHA, self.OTHER_SHA), [self.AGENT_COMMIT]
        )

        for result in (passing, failing):
            report = self_review_check.render_report(result, self.HEAD_SHA)
            assert "do not fail the check" in report
            assert result.notes[0] in report

    @pytest.mark.parametrize(
        ("title", "author"),
        [("chore: bump x", "dependabot[bot]"), ("Release 1.2.3", "someone")],
    )
    def test_skipped_pull_requests(self, title: str, author: str) -> None:
        """Dependabot and release pull requests are not checked."""
        result = self.check("", [self.AGENT_COMMIT], title=title, author=author)

        assert result.skipped_reason
        assert result.passed

    def test_main_exit_codes(self, tmp_path: Path) -> None:
        """The command line exits 0 for a valid and 1 for a stale declaration."""
        body_file = tmp_path / "body.md"
        commits_file = tmp_path / "commits.jsonl"
        body_file.write_text(self.body(), encoding="utf-8")
        commits_file.write_text(
            "\n".join(json.dumps(m) for m in [self.HUMAN_COMMIT, self.AGENT_COMMIT]) + "\n",
            encoding="utf-8",
        )
        args = ["--body-file", str(body_file), "--commits-file", str(commits_file)]

        assert self_review_check.main([*args, "--head-sha", self.HEAD_SHA]) == 0
        assert self_review_check.main([*args, "--head-sha", self.OTHER_SHA]) == 1

    def test_report_for_failure_explains_the_fix(self) -> None:
        """A failing check renders the marked comment with the errors and how to fix them."""
        body = self.body().replace(self.HEAD_SHA, self.OTHER_SHA)
        result = self.check(body, [self.AGENT_COMMIT])

        report = self_review_check.render_report(result, self.HEAD_SHA)

        assert report.startswith(self_review_check.COMMENT_MARKER + "\n")
        assert "check failed" in report
        assert f"- {result.errors[0]}" in report
        assert "How to fix" in report
        assert "gh pr edit" in report
        assert "Reviewed: <full 40-character SHA" in report

    def test_report_keeps_author_text_inside_the_code_block(self) -> None:
        """Backticks from the body cannot close the code block and inject Markdown."""
        body = self.body().replace(self.HEAD_SHA, "````\n@someone")
        result = self.check(body, [self.AGENT_COMMIT])

        report = self_review_check.render_report(result, self.HEAD_SHA)

        fence_match = re.search(r"(?m)^(`{4,})$", report)
        assert fence_match is not None
        fence = fence_match.group(1)
        block = report[fence_match.end() : report.index("\n" + fence + "\n", fence_match.end())]
        assert "@someone" not in report.replace(block, "")
        assert "````" in block

    @pytest.mark.parametrize(
        ("body", "commits", "title", "expected"),
        [
            ("BODY", ["AGENT"], "feat: x", "up to date for"),
            ("- [ ] AI-assisted\n", ["HUMAN"], "feat: x", "not agent-assisted"),
            ("", ["AGENT"], "Release 1.0.0", "does not apply"),
        ],
    )
    def test_report_for_passing_check(
        self, body: str, commits: list[str], title: str, expected: str
    ) -> None:
        """A passing check renders a short marked note."""
        messages = {"AGENT": self.AGENT_COMMIT, "HUMAN": self.HUMAN_COMMIT}
        result = self.check(
            self.body() if body == "BODY" else body, [messages[c] for c in commits], title=title
        )

        report = self_review_check.render_report(result, self.HEAD_SHA)

        assert report.startswith(self_review_check.COMMENT_MARKER + "\n")
        assert "check passed" in report
        assert expected in report

    def test_main_writes_report_file(self, tmp_path: Path) -> None:
        """``--report-file`` receives the report for both outcomes."""
        body_file = tmp_path / "body.md"
        commits_file = tmp_path / "commits.jsonl"
        report_file = tmp_path / "report.md"
        body_file.write_text(self.body(), encoding="utf-8")
        commits_file.write_text(json.dumps(self.AGENT_COMMIT) + "\n", encoding="utf-8")
        args = ["--body-file", str(body_file), "--commits-file", str(commits_file)]

        assert (
            self_review_check.main(
                [*args, "--head-sha", self.HEAD_SHA, "--report-file", str(report_file)]
            )
            == 0
        )
        assert "check passed" in report_file.read_text(encoding="utf-8")
        assert (
            self_review_check.main(
                [*args, "--head-sha", self.OTHER_SHA, "--report-file", str(report_file)]
            )
            == 1
        )
        assert "check failed" in report_file.read_text(encoding="utf-8")

    def test_workflow_matches_the_script(self) -> None:
        """The workflow uses the script's marker and checks the current body, not the event's."""
        workflow = (DIR_PROJECT_ROOT / ".github" / "workflows" / "ai-self-review.yml").read_text(
            encoding="utf-8"
        )

        assert f'COMMENT_MARKER: "{self_review_check.COMMENT_MARKER}"' in workflow
        assert "github.event.pull_request.body" not in workflow
        assert "github.event.pull_request.title" not in workflow

    def test_report_for_failure_links_the_docs(self) -> None:
        """The failure comment links the docs and covers the push."""
        result = self.check(self.body(review="- nothing\n"), [self.AGENT_COMMIT])

        report = self_review_check.render_report(result, self.HEAD_SHA)

        assert f"]({self_review_check.DOCS_URL})" in report
        assert "right after the push" in report
        assert "before every later push" in report
        assert "gh pr edit" in report
        assert "by hand" in report

    def test_read_commit_messages_rejects_non_strings(self, tmp_path: Path) -> None:
        """A commits file line that is not a JSON string is an error."""
        commits_file = tmp_path / "commits.jsonl"
        commits_file.write_text('{"message": "x"}\n', encoding="utf-8")

        with pytest.raises(ValueError, match="expected a JSON string"):
            self_review_check.read_commit_messages(commits_file)

    @staticmethod
    def git_repository(path: Path, *messages: str) -> str:
        """Create a repository with one commit per message; return the SHA of the first."""
        identity = {
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
        }
        env = {**os.environ, **identity}

        def git(*args: str) -> str:
            return subprocess.run(
                ["git", *args], cwd=path, env=env, capture_output=True, text=True, check=True
            ).stdout.strip()

        git("init", "-q")
        for message in messages:
            git("commit", "-q", "--allow-empty", "-m", message)
        return git("rev-list", "--max-parents=0", "HEAD")

    def test_read_git_commits_reads_the_branch(self, tmp_path: Path) -> None:
        """``base..HEAD`` gives the messages after the base, newest first, and the head SHA."""
        base = self.git_repository(tmp_path, "chore: base", self.HUMAN_COMMIT, self.AGENT_COMMIT)

        messages, head_sha = self_review_check.read_git_commits(base, cwd=tmp_path)

        assert [m.strip() for m in messages] == [
            self.AGENT_COMMIT.strip(),
            self.HUMAN_COMMIT.strip(),
        ]
        assert re.fullmatch(r"[0-9a-f]{40}", head_sha)

        # Another head than the checked out one: the commits up to it, and its SHA.
        human_sha = subprocess.run(
            ["git", "rev-parse", "HEAD~1"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        ).stdout.strip()
        messages, sha = self_review_check.read_git_commits(base, cwd=tmp_path, head=human_sha)
        assert ([m.strip() for m in messages], sha) == ([self.HUMAN_COMMIT.strip()], human_sha)

    def test_main_with_git_base_checks_the_local_branch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``--git-base`` needs no commits file: the declaration must name the local HEAD."""
        base = self.git_repository(tmp_path, "chore: base", self.AGENT_COMMIT)
        head_sha = self_review_check.read_git_commits(base, cwd=tmp_path)[1]
        body_file = tmp_path / "pr.md"
        monkeypatch.chdir(tmp_path)

        body_file.write_text(self.body().replace(self.HEAD_SHA, head_sha), encoding="utf-8")
        assert self_review_check.main(["--body-file", str(body_file), "--git-base", base]) == 0
        body_file.write_text(self.body(), encoding="utf-8")
        assert self_review_check.main(["--body-file", str(body_file), "--git-base", base]) == 1

    def test_main_needs_head_sha_with_commits_file(self, tmp_path: Path) -> None:
        """A commits file says nothing about the head, so ``--head-sha`` is required with it."""
        body_file = tmp_path / "body.md"
        commits_file = tmp_path / "commits.jsonl"
        body_file.write_text(self.body(), encoding="utf-8")
        commits_file.write_text(json.dumps(self.AGENT_COMMIT) + "\n", encoding="utf-8")

        with pytest.raises(SystemExit) as exit_info:
            self_review_check.main(
                ["--body-file", str(body_file), "--commits-file", str(commits_file)]
            )
        assert exit_info.value.code == 2


class TestDeviceControllerSkill:
    """The device controller skill and its guideline for human developers."""

    SKILL = DIR_PROJECT_ROOT / "ai" / "skills" / "device-controller" / "SKILL.md"
    GUIDELINE = DIR_PROJECT_ROOT / "docs" / "develop" / "devicecontroller.md"

    @staticmethod
    def rule_ids(path: Path) -> set[str]:
        """Return the ids of the hard rules defined in a file: bold ``DC<n>`` at a line start."""
        text = path.read_text(encoding="utf-8")
        return set(re.findall(r"^(?:- )?\*\*(DC\d+)\b", text, flags=re.MULTILINE))

    def test_skill_and_guideline_define_the_same_rules(self) -> None:
        """Both files define the same hard rules, numbered without gaps from DC1."""
        skill_ids = self.rule_ids(self.SKILL)
        guideline_ids = self.rule_ids(self.GUIDELINE)

        assert skill_ids == guideline_ids
        assert skill_ids == {f"DC{n}" for n in range(1, len(skill_ids) + 1)}

    @staticmethod
    def rules(path: Path) -> dict[str, tuple[str, set[str]]]:
        """Return the title and the references of each hard rule of a file.

        A rule runs from its bold ``DC<n>`` to the next blank line that no indented line
        follows. Its references are its code names (backticked text) and its ADR numbers.

        Returns:
            The title (e.g. ``Safe state.``) and the references, by rule id.
        """
        parts = re.split(
            r"^(?:- )?\*\*(DC\d+)\b", path.read_text(encoding="utf-8"), flags=re.MULTILINE
        )
        rules: dict[str, tuple[str, set[str]]] = {}
        for rule_id, text in zip(parts[1::2], parts[2::2]):
            body = re.split(r"\n\s*\n(?!  )|\n#", text)[0]
            title = body.partition("**")[0].strip()
            references = set(re.findall(r"`([^`]+)`", body))
            references.update(f"ADR {n}" for n in re.findall(r"ADR (\d{4})", body))
            rules[rule_id] = (title, references)
        return rules

    def test_guideline_covers_each_rule_of_the_skill(self) -> None:
        """A rule keeps its title, and the guideline names what the skill's rule names.

        The two texts are written for different readers and may word a rule differently, and
        the guideline may add examples. A change of a rule in the skill that brings a new code
        name or ADR (DC8 gained ``AeozClient`` and ADR 0019) changes the guideline, too.
        """
        skill_rules = self.rules(self.SKILL)
        guideline_rules = self.rules(self.GUIDELINE)

        for rule_id, (title, references) in skill_rules.items():
            guideline_title, guideline_references = guideline_rules[rule_id]
            assert title == guideline_title, rule_id
            assert references <= guideline_references, (rule_id, references - guideline_references)

    def test_rules_detect_a_reference_missing_in_the_guideline(self, tmp_path: Path) -> None:
        """A name the skill's rule adds shows up as missing from the guideline's rule."""
        skill = tmp_path / "skill.md"
        skill.write_text(
            "- **DC1 Client.** Use `AeozClient` (ADR 0019).\n  More `text`.\n\n"
            "- **DC2 Other.** Plain.\n",
            encoding="utf-8",
        )
        guideline = tmp_path / "guideline.md"
        guideline.write_text(
            "**DC1 Client.** Use the client.\n*Why:* `text`.\n\n**DC2 Other.** Plain.\n",
            encoding="utf-8",
        )

        assert self.rules(skill)["DC1"] == ("Client.", {"AeozClient", "text", "ADR 0019"})
        assert self.rules(guideline)["DC1"] == ("Client.", {"text"})
        assert self.rules(skill)["DC2"] == self.rules(guideline)["DC2"] == ("Other.", set())

    def test_rule_ids_ignore_references(self, tmp_path: Path) -> None:
        """Only rule definitions count, not mentions of a rule in the text."""
        page = tmp_path / "page.md"
        page.write_text(
            "**DC1 Safe state.** Text.\n- **DC2 Other.** See DC3 and **DC4** inline.\n",
            encoding="utf-8",
        )

        assert self.rule_ids(page) == {"DC1", "DC2"}

    def test_guideline_includes_the_template(self) -> None:
        """The guideline shows the device page template of the skill."""
        template = self.SKILL.parent / "device-page-template.md"

        assert template.is_file()
        assert (
            "{literalinclude} ../../ai/skills/device-controller/device-page-template.md"
            in self.GUIDELINE.read_text(encoding="utf-8")
        )


class TestAuditPortDiff:
    """Checks for ``scripts/audit_port_diff.py``."""

    @staticmethod
    def _init_repo(path: Path) -> git.Repo:
        repo = git.Repo.init(path, initial_branch="main")
        actor = git.Actor("Test", "test@example.invalid")
        readme = path / "README.md"
        readme.write_text("init\n", encoding="utf-8")
        repo.index.add(["README.md"])
        repo.index.commit("chore: init", author=actor, committer=actor)
        return repo

    def test_audit_diff_catches_layout_and_untracked_files(self, tmp_path: Path) -> None:
        """Working-tree diffs and untracked files both trigger layout/ADR rules."""
        repo = self._init_repo(tmp_path)
        dash_dir = tmp_path / "src/aeoz/applications/aeozdash"
        dash_dir.mkdir(parents=True)
        tracked = dash_dir / "view.py"
        tracked.write_text("import requests\n", encoding="utf-8")
        repo.index.add([str(tracked.relative_to(tmp_path))])

        untracked = tmp_path / "new_mod.py"
        legacy_prefix = "EOS_"
        trailer_prefix = "Refs: "
        untracked.write_text(f"val = '{trailer_prefix}{legacy_prefix}LEGACY'\n", encoding="utf-8")

        roots = audit_port_diff.LayoutRoots()
        hits = audit_port_diff.audit_diff(tmp_path, "HEAD", roots)

        assert any("[ADR-0019-CLIENT]" in h for h in hits)
        assert any("[LAYOUT-ENV]" in h and "new_mod.py" in h for h in hits)
        assert any("[LAYOUT-ENV]" in h and "Refs:" in h for h in hits)

        tracked_only = audit_port_diff.audit_diff(tmp_path, "HEAD", roots, include_untracked=False)
        assert any("[ADR-0019-CLIENT]" in h for h in tracked_only)
        assert not any("new_mod.py" in h for h in tracked_only)
        repo.close()

    def test_check_trailers_ignores_prose_and_checks_range(self, tmp_path: Path) -> None:
        """Prose mentions before the trailer block do not fail ordering; ranges check all commits."""
        repo = self._init_repo(tmp_path)
        actor = git.Actor("Test", "test@example.invalid")
        base_sha = repo.head.commit.hexsha

        (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
        repo.index.add(["a.txt"])
        repo.index.commit(
            "feat: prose test\n\n"
            "Mentioning Ported-from: and Refs: in the body prose.\n\n"
            "Refs: #1\n"
            "Ported-from: Akkudoktor-EOS/EOS#10 abcdef1\n",
            author=actor,
            committer=actor,
        )
        assert audit_port_diff.check_trailers(tmp_path, "HEAD") == []

        (tmp_path / "b.txt").write_text("b\n", encoding="utf-8")
        repo.index.add(["b.txt"])
        repo.index.commit(
            "fix: bad order\n\nPorted-from: Akkudoktor-EOS/EOS#10 abcdef2\nRefs: #1\n",
            author=actor,
            committer=actor,
        )
        issues = audit_port_diff.check_trailers(tmp_path, f"{base_sha}..HEAD")
        assert len(issues) == 1
        assert "out of order" in issues[0]
        repo.close()

    def test_layout_roots_from_config(self, tmp_path: Path) -> None:
        """Custom roots in .aeoz-port-roots.json override default prefixes."""
        (tmp_path / ".aeoz-port-roots.json").write_text(
            json.dumps({"dash_root": "custom/dash", "opt_root": "custom/opt"}),
            encoding="utf-8",
        )
        roots = audit_port_diff.LayoutRoots.load(tmp_path, None, None, None)

        assert roots.dash_prefix == "custom/dash/"
        assert roots.opt_prefix == "custom/opt/"
        assert roots.dash_html_exclude == "custom/dash/components/html.py"

    def test_baseline_resolves_sync_record_and_checks_ancestry(self, tmp_path: Path) -> None:
        """``find_baseline`` picks the newest sync-record SHA and verifies ancestry."""
        repo = self._init_repo(tmp_path)
        actor = git.Actor("Test", "test@example.invalid")
        base_sha = repo.head.commit.hexsha

        (tmp_path / "a.txt").write_text("a\n", encoding="utf-8")
        repo.index.add(["a.txt"])
        head_commit = repo.index.commit("feat: next", author=actor, committer=actor)

        sync_dir = tmp_path / "changelog.d"
        sync_dir.mkdir()
        (sync_dir / "parent-feat-sync.sync.md").write_text(
            f"Synced Akkudoktor-EOS/EOS `feat/sync` to `{head_commit.hexsha}` "
            f"from `{base_sha}` ([#1](https://example.invalid/1)).\n",
            encoding="utf-8",
        )

        info = audit_port_diff.find_baseline(tmp_path, "feat/sync", head_commit.hexsha)
        assert info["source"] == "sync-record"
        assert info["baseline"] == head_commit.hexsha
        assert info["is_ancestor"] is True

        # Non-ancestor baseline fails ancestry check.
        other_repo = tmp_path / "other"
        other = self._init_repo(other_repo)
        other_actor = git.Actor("Other", "other@example.invalid")
        (other_repo / "README.md").write_text("different history\n", encoding="utf-8")
        other.index.add(["README.md"])
        unrelated_commit = other.index.commit(
            "chore: unrelated", author=other_actor, committer=other_actor
        )
        unrelated_sha = unrelated_commit.hexsha

        (sync_dir / "parent-feat-sync.sync.md").write_text(
            f"Synced Akkudoktor-EOS/EOS `feat/sync` to `{unrelated_sha}` "
            f"from `{base_sha}` ([#1](https://example.invalid/1)).\n",
            encoding="utf-8",
        )
        bad = audit_port_diff.find_baseline(tmp_path, "feat/sync", head_commit.hexsha)
        assert bad["baseline"] == unrelated_sha
        assert bad["is_ancestor"] is False
        (tmp_path / "CHANGELOG.md").write_text(
            f"Synced Akkudoktor-EOS/EOS `feat/sync` to `{head_commit.hexsha}`", encoding="utf-8"
        )
        stale_record = audit_port_diff.find_baseline(tmp_path, "feat/sync", head_commit.hexsha)
        assert stale_record["baseline"] == head_commit.hexsha
        assert stale_record["is_ancestor"] is True
        other.close()
        repo.close()

    def test_reconcile_sync_detects_trailers_and_duplicates(self, tmp_path: Path) -> None:
        """``reconcile_sync`` collects Ported-from trailers and flags duplicate parent SHAs."""
        repo = self._init_repo(tmp_path)
        actor = git.Actor("Test", "test@example.invalid")
        base_sha = repo.head.commit.hexsha

        # Point origin/main at base_sha so <base-ref>..HEAD has a well-defined range.
        repo.create_remote("origin", str(tmp_path))
        repo.git.update_ref("refs/remotes/origin/main", base_sha)

        parent_sha = "abcdef1234567"
        for idx, name in enumerate(("one.txt", "two.txt"), start=1):
            (tmp_path / name).write_text(f"{idx}\n", encoding="utf-8")
            repo.index.add([name])
            repo.index.commit(
                f"feat: part {idx}\n\nPorted-from: Akkudoktor-EOS/EOS#42 {parent_sha}\n",
                author=actor,
                committer=actor,
            )

        info = audit_port_diff.reconcile_sync(tmp_path, "origin/main")
        assert info["commit_count"] == 2
        assert info["duplicate_ported_from"] == [parent_sha]
        assert all(c["ported_from"] == [parent_sha] for c in info["commits"])
        repo.close()


class TestCheckTestMocks:
    """Checks for ``scripts/check_test_mocks.py``."""

    def test_flags_legacy_mocks(self, tmp_path: Path) -> None:
        """Detect qualified, object and string patch targets."""
        test_file = tmp_path / "test_sample.py"
        test_file.write_text(
            "@responses.activate\n"
            "def test_old(monkeypatch):\n"
            "    monkeypatch.setattr('requests.get', lambda *a, **k: None)\n"
            "    monkeypatch.setattr('page.requests.get', lambda: {})\n"
            "    mocker.patch.object(page, 'eos_plan')\n"
            "    monkeypatch.setattr(eosstatus, 'load', lambda: {})\n",
            encoding="utf-8",
        )
        findings = check_test_mocks.audit_test_file(test_file)

        assert sum("[MOCK-PATCH]" in f for f in findings) == 4
        assert any("[MOCK-LIB]" in f for f in findings)

    def test_clean_test_file_passes(self, tmp_path: Path) -> None:
        """Allow tests using the AEOZ client fixture."""
        test_file = tmp_path / "test_clean.py"
        test_file.write_text(
            "def test_new(aeoz_client_for):\n    assert aeoz_client_for is not None\n",
            encoding="utf-8",
        )
        assert check_test_mocks.audit_test_file(test_file) == []


class TestDiffGoldens:
    """Check default insertion across a batch of recorded results."""

    def test_apply_checks_entire_batch(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """An allowed addition never hides a change and clean output stays concise."""
        first = tmp_path / "first.json"
        second = tmp_path / "second.json"
        first.write_text('{"settings": {}}', encoding="utf-8")
        second.write_text('{"settings": {"flag": true}}', encoding="utf-8")
        with git.Repo.init(tmp_path) as repo:
            repo.index.add([first.name, second.name])
            actor = git.Actor("Test", "test@example.invalid")
            repo.index.commit("init", author=actor, committer=actor)
            args = [
                "diff_goldens",
                "--repo",
                str(tmp_path),
                "--allow-key",
                "settings.flag",
                "--set-default",
                "settings.flag=false",
                "--apply",
                first.name,
                second.name,
            ]
            monkeypatch.setattr(sys, "argv", args)
            second.write_text('{"settings": {"flag": 1}}', encoding="utf-8")
            assert diff_goldens.main() == 1
            second.write_text('{"settings": {}, "settings": {"flag": true}}', encoding="utf-8")
            with pytest.raises(SystemExit, match="2"):
                diff_goldens.main()
            assert first.read_text(encoding="utf-8") == '{"settings": {}}'
            second.write_text('{"settings": {"flag": true}}', encoding="utf-8")
            assert diff_goldens.main() == 0
            output = capsys.readouterr().out
            assert "Checked 2 file(s): 0 unexpected change(s)." in output
            assert "first.json: OK" not in output
            assert json.loads(first.read_text(encoding="utf-8")) == {"settings": {"flag": False}}
            second.write_text('{"settings": {"flag": 1}}', encoding="utf-8")
            monkeypatch.setattr(
                sys,
                "argv",
                [
                    "diff_goldens",
                    "--verbose",
                    "--repo",
                    str(tmp_path),
                    "--allow-key",
                    "settings.flag",
                    first.name,
                    second.name,
                ],
            )
            assert diff_goldens.main() == 1
            output = capsys.readouterr().out
            assert "--- HEAD:second.json" in output
            assert "unexpected change (use --verbose" not in output

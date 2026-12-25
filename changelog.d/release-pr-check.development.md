The CI job `changelog / release` checks release pull requests with `scripts/check_release_pr.py`:
only version files, the generated documentation and `CHANGELOG.md` change, all fragments are
collected, the release heading matches `VERSION_BASE` and `VERSION_DATE`, the version is higher
than the one of the base, and a release with breaking changes raises the minor version (0.x) or
the major version (from 1.0 on). This check and reading the release entries are the self-review of
an AI-assisted release pull request.

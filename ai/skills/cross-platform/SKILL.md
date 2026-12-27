---
name: cross-platform
description: Use when code or tests read or write files, build paths, check file modes, create symlinks, replace or delete files, use temporary directories or start subprocesses: AEOZ also runs on Windows and macOS.
---

# Cross-platform

AEOZ runs on Linux, macOS and Windows. The pull request CI runs on Linux only; the
`Cross-platform check` workflow runs the tests on macOS and Windows weekly, for dependency
changes and on pull requests with the label `cross-platform`. A Windows bug in an ordinary pull
request without the label shows up on `main`, days later. Each rule below names the case where
it broke.

## Rules

- **Text files are UTF-8, by name.** Pass `encoding="utf-8"` to `open()`, `Path.read_text()`,
  `Path.write_text()` and to `subprocess.run(..., text=True)`. The default is the locale's
  encoding, cp1252 on Windows (lazy-import probe, Akkudoktor-EOS/EOS#1811). ruff enforces this
  for files (`PLW1514`), not for `subprocess`.
- **Compare text, not bytes, after writing text.** `write_text()` turns `\n` into `\r\n` on
  Windows. Read back with `read_text()`, or write with `newline="\n"` when the bytes matter.
- **Build paths with `pathlib`.** Compare `Path` objects in tests, never strings with `/`. Use
  `as_posix()` only where a `/` path is part of the format: URLs, JSON, configuration keys.
- **POSIX file modes are POSIX-only.** A test of `0o600`/`0o700` gets
  `@pytest.mark.skipif(os.name == "nt", reason="Windows has no POSIX file modes")`. Keep the
  platform-independent part (no temporary file left behind) in a test of its own, so it still
  runs on Windows (run log, b0661/AEOZ#94).
- **Symlinks need a privilege on Windows.** Tests create them with the `symlink_or_skip` fixture
  of `tests/conftest.py` (Akkudoktor-EOS/EOS#1812).
- **Close a file before replacing or deleting it.** Windows refuses `os.replace()` and unlinking
  of an open file. Close handles, databases (LMDB) and loggers first (Akkudoktor-EOS/EOS#1814).
- **Expect no temporary directory.** A read-only root file system or a container may have none.
  Work without it where it is only a convenience, as `write_config_file()` replaces the file
  without its temporary copy (Akkudoktor-EOS/EOS#1815).
- **Linux-only facilities say so.** Code reading `/proc` or `/sys` handles their absence; a test
  that needs them gets `skipif(not sys.platform.startswith("linux"), reason=...)`.

## Verify

When a change touches one of the triggers above, give its pull request the label
`cross-platform`. The `Cross-platform check` then runs on the pull request and again on every
push to it, so its result always belongs to the head of the pull request:

```bash
gh pr edit <number> --add-label cross-platform
```

If `gh pr edit` fails, add the label through the API:
`gh api repos/b0661/AEOZ/issues/<number>/labels -f "labels[]=cross-platform"`. A branch without a
pull request runs the check on demand: `gh workflow run cross-platform.yml --ref <branch>`.

macOS runners are often unavailable; a macOS job cancelled without any step is no result, say so
instead of counting it as passed.

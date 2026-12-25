ruff checks and formats `scripts/` with the rules of the source code; the scripts may run the
tools of the development environment as subprocesses. `convert_lightweight_tags.py` runs git
without a shell.
`.git-blame-ignore-revs` lists the formatting commit, so `git blame` can skip it.

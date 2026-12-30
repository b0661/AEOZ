AGENTS.md names `scripts/agent_commit.py` as the way agents commit: it stages only the paths it is
given and runs the hook checks, so a broad `git add` no longer stages untracked files of the
developer.

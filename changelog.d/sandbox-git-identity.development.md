The launchers of the AI sandbox (`ai/run.sh`, `ai/run.ps1`, `ai/run.bat`) give the commits in the
sandbox the git identity of the host: they read `git config user.name` and `user.email` at every
start unless `GIT_USER_NAME` and `GIT_USER_EMAIL` are set.

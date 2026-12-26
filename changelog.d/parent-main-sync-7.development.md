**Branch sync skill.** The `parent-project-port` skill asks every question of a branch sync in one
round after assessing all parent commits, so the sync runs without interruption afterwards. It
tests batches of commits that share no module together and runs `make test-ci` once at the end.

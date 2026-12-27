**Cross-platform check by label.** The `Cross-platform check` workflow also runs on pull requests
with the label `cross-platform`, again on every push to them, so its result belongs to the head of
the pull request. The `cross-platform` skill asks for the label on changes that touch files, paths,
temporary directories or subprocesses, instead of a manual run of the workflow.

In the AI sandbox the `make` test targets write pytest's temporary files to
`~/.cache/eos-pytest-tmp` instead of the in-memory `/tmp`, unless `TMPDIR` is given, and
`make test-ci` empties that folder first: a full run no longer fills the memory of the sandbox.

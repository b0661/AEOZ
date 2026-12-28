`AGENTS.md` asks agents to protect existing behavior: list the callers and the features that share
the state of the changed code, check them against the base branch and name each intended change
under **Breaking:**. Before the self-review of a code change, an independent reviewer with a fresh
context looks for bugs and proves each with a failing test or a run
([Akkudoktor-EOS/EOS#1945](https://github.com/Akkudoktor-EOS/EOS/pull/1945)).

Pull requests describe their changes in changelog fragments in `changelog.d/` instead of editing
`CHANGELOG.md`, as in the parent project (Akkudoktor-EOS/EOS#1860); they are collected into
`CHANGELOG.md` when a release is prepared (`scripts/changelog_collect.py`). AEOZ adds the
categories `development` and `sync`. Parent-project syncs keep their sync record in
`changelog.d/parent-<branch>.sync.md`, and `scripts/port_parent_patch.py` carries the fragments
of parent commits over.

`scripts/changelog_collect.py` replaces `CHANGELOG.md` in one step and deletes the fragments only
after that. A fragment that cannot be deleted is named, since a second run would add its entry
again.

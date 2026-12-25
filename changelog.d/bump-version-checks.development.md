The `Bump Version` workflow runs `tests/test_doc.py` and `tests/test_version.py` on the development
version before it opens its pull request, which starts no tests of its own; if they fail, it opens
no pull request.

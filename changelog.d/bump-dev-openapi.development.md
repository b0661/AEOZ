The pull request of the dev version after a release also sets the version of the OpenAPI
description (`openapi.json`, `docs/_generated/openapi.md`), so `tests/test_doc.py` no longer fails
on main after it is merged.

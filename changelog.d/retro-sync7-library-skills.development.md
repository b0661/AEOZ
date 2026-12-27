**Library skills follow the libraries.** `ai/skills/libraries/fastapi` is updated to the skill
FastAPI 0.168.3 ships. `scripts/update_library_skills.py` copies it from the installed package, and
`tests/test_ai.py` fails when the copy differs from the installed FastAPI, or the MonsterUI
version named in the `monsterui` skill from the pin in `pyproject.toml`.

The `install`, `dist` and `gen-docs` Make targets no longer create the obsolete `version.txt` file.
They continue to detect the project version through `scripts/get_version.py` and
`src/aeoz/core/version.py`.

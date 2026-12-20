# Publishing AEOZ to PyPI

This document describes how AEOZ releases are built and published to
[PyPI](https://pypi.org/), using `uv` and GitHub Actions Trusted
Publishing (OIDC).

The recommended setup does **not** require a long-lived PyPI password or
API token in GitHub Secrets.

## 1. Overview

AEOZ uses two GitHub Actions workflows for a release:

1.  **Bump Version** runs after a push to `main`. It calculates the
    version, creates a release tag when appropriate, starts the Docker
    image build, and opens a pull request to bump the development
    version.
2.  **PyPI publishing** runs after the Bump Version workflow has
    completed successfully. It retrieves the release tag, builds the
    wheel and source distribution, and publishes those distributions to
    PyPI.

The publishing workflow is named:

``` text
.github/workflows/pypi-publish.yml
```

The sequence is:

``` text
Push to main
    |
    v
Bump Version workflow
    |
    +-- Calculate version
    +-- Create release tag (for a release version)
    +-- Start Docker image build
    +-- Open development-version PR
    +-- Upload release information artifact
    |
    v
Bump Version workflow completes successfully
    |
    v
pypi-publish.yml (workflow_run)
    |
    +-- Retrieve release information
    +-- Skip if this was not a release
    +-- Check out the release tag
    +-- Generate version.txt
    +-- Build wheel and sdist with uv
    +-- Upload distribution artifact
    |
    v
Publish job
    |
    +-- Download distributions
    +-- Authenticate to PyPI through OIDC
    +-- Run uv publish
```

The build and publish jobs are separate. Only the publish job receives
`id-token: write`, which is needed for OIDC authentication.

## 2. Configure Trusted Publishing on PyPI

Trusted Publishing allows PyPI to verify that a publishing request comes
from the configured GitHub repository and workflow. GitHub Actions
requests a short-lived OIDC token; PyPI validates its identity and
grants publishing access.

No PyPI token needs to be stored in GitHub.

For the AEOZ project, open the [AEOZ PyPI publishing
settings](https://pypi.org/manage/project/aeoz/settings/publishing/) and
add a GitHub Actions publisher with these values:

  Field               Value
  ------------------- --------------------
  Owner               `b0661`
  Repository name     `aeoz`
  Workflow filename   `pypi-publish.yml`
  Environment name    `pypi`

The workflow filename must match the file in `.github/workflows/`
exactly. The environment name must also match the publishing job's
GitHub Actions environment.

If the project has not yet been created on PyPI, configure a pending
publisher in the account's publishing settings instead. The first
successful trusted publication can create the project.

## 3. Configure the GitHub environment

In the `b0661/aeoz` repository:

1.  Open **Settings → Environments**.
2.  Create an environment named `pypi`.
3.  Optionally add required reviewers if publication should require
    manual approval.

The environment name is part of the Trusted Publisher identity and must
match the `environment` in the publishing job.

## 4. Version handling

The AEOZ project declares its version as dynamic in `pyproject.toml`:

``` toml
[project]
name = "aeoz"
dynamic = ["version"]

[tool.setuptools.dynamic]
version = { file = "version.txt" }
```

The build therefore needs `version.txt` to exist before setuptools
prepares the package metadata.

The release workflow derives the version from the release tag. For
example:

``` text
Git tag:       v1.2.0
version.txt:   1.2.0
```

The version-generation step should run before `uv build`.

The source distribution must include `version.txt`, because a wheel may
be built from the source distribution during the build process.
Setuptools includes files referenced by dynamic metadata in the source
distribution in supported recent versions; nevertheless, verify this
when changing packaging configuration.

## 5. Bump Version workflow integration

The Bump Version workflow must upload release information so the
publishing workflow can identify the release tag. The workflow's
top-level name is `Bump Version`.

In the existing tag step (which has `id: tagging`), the `release_commit`
output is set when the release tag points to the current commit:

``` bash
if [ "$(git rev-parse "$TAG^{commit}")" = "$(git rev-parse HEAD)" ]; then
  echo "release_commit=true" >> "$GITHUB_OUTPUT"
fi
```

Initialize the output to `false` before the conditional so it is always
defined:

``` bash
echo "release_commit=false" >> "$GITHUB_OUTPUT"

if [ "$(git rev-parse "$TAG^{commit}")" = "$(git rev-parse HEAD)" ]; then
  echo "release_commit=true" >> "$GITHUB_OUTPUT"
fi
```

After the existing release/tagging steps, add steps to record and upload
the release tag:

``` yaml
      - name: Record release tag
        run: |
          if [ "${RELEASE_COMMIT}" = "true" ]; then
            echo "v${VERSION}" > release-tag.txt
          else
            echo "skip" > release-tag.txt
          fi
        env:
          VERSION: ${{ steps.calc.outputs.version }}
          RELEASE_COMMIT: ${{ steps.tagging.outputs.release_commit }}

      - name: Upload release information
        uses: actions/upload-artifact@v4
        with:
          name: release-info
          path: release-tag.txt
          retention-days: 7
```

`RELEASE_COMMIT` is an environment variable populated from
`steps.tagging.outputs.release_commit`. The `steps.tagging` reference
works because the existing tag step has `id: tagging`.

The `skip` value prevents a development-version run, or a run that did
not create/confirm a release tag for the current commit, from being
published.

## 6. PyPI publishing workflow

Create `.github/workflows/pypi-publish.yml`.

The following is a structural example of the workflow. Keep the action
versions aligned with the versions used and approved by the repository.

``` yaml
name: Publish AEOZ to PyPI

on:
  workflow_run:
    workflows:
      - "Bump Version"
    types:
      - completed
    branches:
      - main

permissions:
  contents: read

jobs:
  build:
    name: Build distributions
    runs-on: ubuntu-latest
    if: github.event.workflow_run.conclusion == 'success'

    permissions:
      actions: read
      contents: read

    outputs:
      skip: ${{ steps.release.outputs.skip }}
      tag: ${{ steps.release.outputs.tag }}

    steps:
      - name: Download release information
        uses: actions/download-artifact@v4
        with:
          name: release-info
          run-id: ${{ github.event.workflow_run.id }}
          github-token: ${{ secrets.GITHUB_TOKEN }}
          path: .release

      - name: Read release tag
        id: release
        run: |
          TAG="$(cat .release/release-tag.txt)"

          if [ "$TAG" = "skip" ]; then
            echo "skip=true" >> "$GITHUB_OUTPUT"
            echo "No release to publish."
            exit 0
          fi

          if [[ ! "$TAG" =~ ^v[0-9] ]]; then
            echo "Invalid release tag: $TAG"
            exit 1
          fi

          echo "skip=false" >> "$GITHUB_OUTPUT"
          echo "tag=$TAG" >> "$GITHUB_OUTPUT"

      - name: Checkout release tag
        if: steps.release.outputs.skip != 'true'
        uses: actions/checkout@v4
        with:
          ref: ${{ steps.release.outputs.tag }}
          persist-credentials: false

      - name: Install uv
        if: steps.release.outputs.skip != 'true'
        uses: astral-sh/setup-uv@v8

      - name: Install Python
        if: steps.release.outputs.skip != 'true'
        run: uv python install 3.13

      - name: Generate version.txt
        if: steps.release.outputs.skip != 'true'
        env:
          VERSION: ${{ steps.release.outputs.tag }}
        run: |
          python -c "import os; from pathlib import Path; Path('version.txt').write_text(os.environ['VERSION'].removeprefix('v'), encoding='utf-8')"

      - name: Build distributions
        if: steps.release.outputs.skip != 'true'
        run: uv build --no-sources

      - name: Upload distributions
        if: steps.release.outputs.skip != 'true'
        uses: actions/upload-artifact@v4
        with:
          name: aeoz-dist
          path: dist/
          if-no-files-found: error
          retention-days: 7

  publish:
    name: Publish to PyPI
    runs-on: ubuntu-latest
    needs: build
    if: needs.build.outputs.skip != 'true'

    environment:
      name: pypi
      url: https://pypi.org/project/aeoz/

    permissions:
      id-token: write

    steps:
      - name: Install uv
        uses: astral-sh/setup-uv@v8

      - name: Download distributions
        uses: actions/download-artifact@v4
        with:
          name: aeoz-dist
          path: dist/

      - name: Publish to PyPI
        run: uv publish dist/*
```

### Important workflow details

-   `workflow_run` waits until the named Bump Version workflow has
    completed. The `if` condition ensures that only successful runs
    proceed.
-   The `workflow_run` event is used because a tag pushed with the
    repository's `GITHUB_TOKEN` does not normally trigger another `push`
    workflow. A `workflow_run` event is not subject to that suppression.
-   The release information artifact is downloaded from the specific
    Bump Version run using `github.event.workflow_run.id`.
-   The build job checks out the release tag, not the current `main`
    branch. This ensures that the published source corresponds to the
    tagged release.
-   The build job has no `id-token: write` permission.
-   The publish job does not check out or execute the repository. It
    only downloads the built distributions and uploads them to PyPI.
-   `needs: build` ensures that publishing cannot start until the build
    job succeeds.
-   The publish job's `pypi` environment must match the Trusted
    Publisher configuration on PyPI.

Because `workflow_run` workflows can be security-sensitive, keep the
workflow definition on the default branch and restrict who can create or
modify release tags and the Bump Version workflow. Do not execute
untrusted pull-request code in the privileged publishing job.

## 7. Build outputs: wheel and source distribution

`uv build` creates both distributions by default:

``` text
dist/
├── aeoz-1.2.0-py3-none-any.whl
└── aeoz-1.2.0.tar.gz
```

The `.whl` is the wheel; the `.tar.gz` is the source distribution
(sdist).

To inspect the files locally:

``` bash
unzip -l dist/*.whl
tar -tzf dist/*.tar.gz
```

For the dynamic version file, check that the source distribution
contains `version.txt`:

``` bash
tar -tzf dist/*.tar.gz | grep version.txt
```

To build locally, generate `version.txt` first, then run:

``` bash
uv build
```

## 8. Manual publishing and API-token fallback

Trusted Publishing is the preferred method for GitHub Actions. For a
local/manual publication, or if Trusted Publishing is unavailable,
`uv publish` can also authenticate with a PyPI API token.

1.  Create a PyPI API token in your PyPI account settings.
2.  Store it securely; do not commit it to the repository.
3.  Set `UV_PUBLISH_TOKEN` in the shell environment and publish:

``` bash
export UV_PUBLISH_TOKEN='pypi-...'
uv publish dist/*
```

For GitHub Actions using an API token instead of Trusted Publishing,
store the token as a GitHub Actions secret and expose it as
`UV_PUBLISH_TOKEN` only to the publishing step. Do not configure both
methods unnecessarily.

## 9. Release checklist

Before creating a release:

-   [ ] The changes intended for release are merged into `main`.
-   [ ] The Bump Version workflow completes successfully.
-   [ ] The workflow calculates the expected release version.
-   [ ] The release tag points to the intended commit.
-   [ ] The `release-info` artifact contains the expected tag.
-   [ ] The PyPI Trusted Publisher is configured for owner `b0661`,
    repository `aeoz`, workflow `pypi-publish.yml`, and environment
    `pypi`.
-   [ ] The GitHub `pypi` environment exists.
-   [ ] The wheel and sdist build successfully.
-   [ ] The sdist contains `version.txt` and the packaged application
    assets.
-   [ ] The publishing job succeeds.

A release is initiated by the normal push-to-`main` process. The Bump
Version workflow creates the release tag and the downstream publishing
workflow handles the PyPI publication.

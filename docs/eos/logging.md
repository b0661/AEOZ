% SPDX-License-Identifier: Apache-2.0
(logging-page)=

# Logging

The `EOS` automatically records important events and messages to help you understand what’s
happening and to troubleshoot problems.

## How Logging Works

- By default, logs are shown in your terminal (console).
- You can also save logs to a file for later review.
- Log files are rotated automatically to avoid becoming too large.

## Controlling Log Details

### 1. Command-Line Option

Set the amount of log detail shown on the console by using `--log_level` when starting the AEOZ application.

Example:

```{eval-rst}
.. tabs::

  .. tab:: Windows

     .. code-block:: powershell

        uv run python -m aeoz.applications.aeoz.main --log_level DEBUG

  .. tab:: Linux

     .. code-block:: bash

        uv run python -m aeoz.applications.aeoz.main --log_level DEBUG

```

Common levels:

- DEBUG (most detail)
- INFO (default)
- WARNING
- ERROR
- CRITICAL (least detail)

### 2. Configuration File

You can also set logging options in your EOS configuration file (EOS.config.json).

```Json
{
  "logging": {
    "console_level": "INFO",
    "file_level": "DEBUG"
  }
}
```

### 3. Environment Variable

You can also control the log level by setting the `AEOZ_LOGGING__CONSOLE_LEVEL` and the
`AEOZ_LOGGING__FILE_LEVEL` environment variables.

```bash
  AEOZ_LOGGING__CONSOLE_LEVEL="INFO"
  AEOZ_LOGGING__FILE_LEVEL="DEBUG"
```

## File Logging

If the `file_level` configuration is set, log records are written to a rotating log file. The log
file is in the data output directory and named `eos.log`. You may directly read the file or use
the `/v1/logging/log` endpoint to access the file log.

The endpoint returns the matching entries as written to the file, one JSON object per entry with
the formatted `text` and the loguru `record` (level, message, time and more):

- `level` returns only the entries of exactly this level, `contains` matches the message
  (ignoring case).
- `from_time` and `to_time` take ISO 8601 times. A time without a UTC offset is in the
  location's time zone (`general.timezone`), or in UTC when no location is set.
- `limit` caps the number of entries. Without `tail` the oldest matching entries are returned,
  with `tail=true` the newest, both in file order.
- Only the current `eos.log` is read, not the files left by log rotation. Lines that are not
  log entries, such as a line still being written, are skipped.
- Without a log file the endpoint answers 404, an invalid filter 400 and a `limit` below 1 422.

```bash
# the newest warning
curl "http://localhost:8603/v1/logging/log?tail=true&limit=1&level=WARNING"
```

:::{admonition} Note
:class: note
The `/v1/logging/log` endpoint needs file logging to be enabled. Otherwise old or no logging
information is provided.
:::

## Reviewing a failed run

Each energy management run keeps a **run log** (ADR 0023): what a run did and met, without the
application log. It holds

- the run: run ID, mode, algorithm, start and end, and the outcome (`completed`, `failed`,
  `aborted`),
- the versions of AEOZ, Python and the operating system,
- the stages of the run with their outcome,
- the issues: the problems the parameter preparation reported with the fallback applied, and
  every other warning and error logged during the run, each with its stage,
- the failures: the exceptions that stopped a part of the run, with the file, line and function
  of each frame (no source lines, no variables),
- the forecast coverage of an optimization run (see the optimization documentation),
- the configuration the run started with.

The configuration leaves out every private setting: the location, paths, hosts, ports, URLs,
trusted host names, frame origins, entity and site IDs, and free texts that name people or places.
Secret values are masked as `***`, also in messages (passwords of URLs, tokens and API keys in
`key=value` form, bearer tokens). Messages are kept otherwise, cut to 500 characters.

Where to find it:

- The **Run Log** card of the **Plan** page of AEOZdash shows the latest optimization run.
- The AEOZ application saves the run log of a run that failed, was aborted or had an error to
  `run-logs/<run_id>.json` in the data output directory, readable by its owner only (on Windows
  the access rights of the data output directory apply), and keeps the newest `ems.run_log_keep`
  (default 10, 0 saves none). The card **Run logs** of the **Admin** page lists, shows,
  downloads and shares them.
- `GET /v1/energy-management/run-log` returns the latest run log (`?mode=OPTIMIZATION` of the
  latest optimization run), `GET /v1/energy-management/run-logs` lists the saved ones and
  `GET /v1/energy-management/run-logs/{run_id}` returns one (`?download=true` as a file).
- A failed `POST /v1/prediction/update` answers with the `run_id` of its run log.

:::{admonition} Read before sharing
:class: warning
Read a run log before you attach it to an issue. Private settings are left out and secrets are
masked, but a message may still name something you do not want to share, e.g. a device name.
:::

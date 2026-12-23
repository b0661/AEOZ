"""The AEOZdash configuration: the settings only AEOZdash uses (ADR 0022).

AEOZdash keeps them itself, in ``AEOZdash.config.json`` in its user data directory
(``/data/aeozdash`` in the container and in Home Assistant); the AEOZ application does not handle
them. The model is ``AEOZdashSettings``. The file holds the settings that differ from the defaults
and the AEOZ version that wrote it; without a file the defaults apply.

- A file that can not be read or is not a valid AEOZdash configuration is ignored with a warning:
  AEOZdash shows the defaults. Before a change (a setting, an upload, an edit, a reset) replaces
  or removes a file that is not valid, the file is moved to ``AEOZdash.config.json.invalid``; a
  file that can not be read is never replaced.
- A change made by AEOZdash applies at once; a file changed by other means after at most
  ``CONFIG_RECHECK_S``.
- Changes are written under a lock and atomically: concurrent changes keep each other, and a
  reader never sees a part of a file.
- There are no environment variable overrides: the file is the only source.
"""

import json
import math
import threading
import time
from pathlib import Path
from typing import Any, Optional, Union

from loguru import logger

from aeoz.applications.aeozdash import context
from aeoz.applications.aeozdash.aeozdashsettings import AEOZdashSettings
from aeoz.applications.aeozdash.translation import N_
from aeoz.applications.aeozdash.userdata import write_atomic
from aeoz.core.pydantic import ValidationError
from aeoz.core.version import __version__

#: Name of the AEOZdash configuration file in the user data directory of AEOZdash.
CONFIG_FILE_NAME = "AEOZdash.config.json"

#: Suffix an invalid file is moved to before a change of AEOZdash replaces or removes it.
INVALID_FILE_SUFFIX = ".invalid"

#: Longest time a change of the file by other means than AEOZdash takes to apply, in seconds.
CONFIG_RECHECK_S = 1.0

#: Largest AEOZdash configuration that is read, uploaded or saved, in bytes.
CONFIG_MAX_BYTES = 1024 * 1024


class AEOZdashConfigError(ValueError):
    """Why an AEOZdash configuration or a change of it is refused, or can not be stored.

    The message is English, for the log; ``template`` and ``values`` give it in the display
    language with ``tr(error.template, **error.values)``.

    Attributes:
        template: English text with ``{name}`` placeholders, marked for translation.
        values: Values of the placeholders.
    """

    def __init__(self, template: str, **values: object) -> None:
        super().__init__(template.format(**values))
        self.template = template
        self.values = values


def config_file() -> Path:
    """The AEOZdash configuration file, in the user data directory of AEOZdash."""
    return context.user_data_directory / CONFIG_FILE_NAME


def _validation_errors(error: ValidationError) -> str:
    """The errors of a validation, short: ``<path>: <message>`` per error."""
    return "; ".join(
        f"{'/'.join(str(part) for part in item['loc']) or '(file)'}: {item['msg']}"
        for item in error.errors()
    )


def parse_config(content: Union[str, bytes]) -> AEOZdashSettings:
    """Read an AEOZdash configuration from the text of a file.

    Args:
        content: The JSON text, e.g. of an uploaded or edited file.

    Returns:
        The settings.

    Raises:
        AEOZdashConfigError: The text is too large, no JSON object or no valid AEOZdash
            configuration; the message says why.
    """
    data = content.encode("utf-8") if isinstance(content, str) else content
    if len(data) > CONFIG_MAX_BYTES:
        raise AEOZdashConfigError(
            N_("The AEOZdash configuration is larger than {size} kB."),
            size=CONFIG_MAX_BYTES // 1024,
        )
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise AEOZdashConfigError(
            N_("The AEOZdash configuration is not valid JSON: {error}"), error=e
        ) from e
    if not isinstance(parsed, dict):
        raise AEOZdashConfigError(N_("The AEOZdash configuration must be a JSON object."))
    try:
        return AEOZdashSettings.model_validate(parsed)
    except ValidationError as e:
        raise AEOZdashConfigError(
            N_("The AEOZdash configuration is not valid: {error}"), error=_validation_errors(e)
        ) from e


def config_text(settings: AEOZdashSettings) -> str:
    """The text of the file for the settings: the values that differ from the defaults.

    Args:
        settings: The settings.

    Returns:
        Formatted JSON, the version first.
    """
    values = settings.model_dump(mode="json", exclude_defaults=True)
    values.pop("version", None)
    sections = {key: value for key, value in values.items() if value != {}}
    return (
        json.dumps({"version": settings.version, **sections}, indent=2, ensure_ascii=False) + "\n"
    )


def _read(path: Path) -> AEOZdashSettings:
    """The settings of a file; the defaults without a file.

    Raises:
        OSError: The file can not be read.
        AEOZdashConfigError: The file is not a valid AEOZdash configuration.
    """
    try:
        with path.open("rb") as file:
            content = file.read(CONFIG_MAX_BYTES + 1)
    except FileNotFoundError:
        return AEOZdashSettings()
    return parse_config(content)


def _write(path: Path, settings: AEOZdashSettings) -> AEOZdashSettings:
    """Write the settings with the current version; the settings as written.

    Raises:
        AEOZdashConfigError: The file can not be written; it keeps its former content.
    """
    written = settings.model_copy(update={"version": __version__})
    try:
        write_atomic(path, config_text(written).encode("utf-8"))
    except OSError as e:
        raise AEOZdashConfigError(
            N_("Can not write the AEOZdash configuration {file}: {error}"), file=path, error=e
        ) from e
    return written


def _read_for_change(file: Path) -> tuple[AEOZdashSettings, Optional[AEOZdashConfigError]]:
    """The settings a change starts from, and why the file is not valid.

    Returns:
        The settings of the file, the defaults without a file or for a file that is not valid;
        the reason for a file that is not valid, else None.

    Raises:
        AEOZdashConfigError: The file can not be read; nothing may replace it unseen.
    """
    try:
        return _read(file), None
    except AEOZdashConfigError as e:
        return AEOZdashSettings(), e
    except OSError as e:
        raise AEOZdashConfigError(
            N_("Can not read the AEOZdash configuration {file}: {error}"), file=file, error=e
        ) from e


def _keep_invalid(file: Path, reason: AEOZdashConfigError) -> None:
    """Move a file that is not valid aside, before a change replaces or removes it.

    The file is moved to ``<name>.invalid``; a former one there is replaced.

    Raises:
        AEOZdashConfigError: The file can not be moved; it stays as it is.
    """
    copy = file.with_name(file.name + INVALID_FILE_SUFFIX)
    try:
        file.replace(copy)
    except OSError as e:
        raise AEOZdashConfigError(
            N_("Can not keep the invalid AEOZdash configuration {file}: {error}"),
            file=file,
            error=e,
        ) from e
    logger.warning(f"The invalid AEOZdash configuration {file} is kept as {copy}: {reason}")


class AEOZdashConfig:
    """The AEOZdash configuration of this AEOZdash, read from and written to its file.

    Thread safe. ``current()`` serves the settings from memory and checks the file again at most
    every ``CONFIG_RECHECK_S``; the changes apply at once.
    """

    def __init__(self) -> None:
        """Start without having read the file."""
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._checked = -math.inf
        self._state: Optional[tuple[Path, Optional[tuple[int, int]]]] = None
        self._settings = AEOZdashSettings()

    @staticmethod
    def _file_state(path: Path) -> tuple[Path, Optional[tuple[int, int]]]:
        """The file with its modification time and size; None as these without a file."""
        try:
            stat = path.stat()
        except OSError:
            return path, None
        return path, (stat.st_mtime_ns, stat.st_size)

    def current(self) -> AEOZdashSettings:
        """The settings, read again if the file changed; the defaults if it is not valid."""
        with self._lock:
            now = time.monotonic()
            if now - self._checked < CONFIG_RECHECK_S:
                return self._settings
            self._checked = now
            path = config_file()
            state = self._file_state(path)
            if state != self._state:
                try:
                    self._settings = _read(path)
                except (OSError, AEOZdashConfigError) as e:
                    logger.warning(f"AEOZdash uses its default settings, {path} is ignored: {e}")
                    self._settings = AEOZdashSettings()
                self._state = state
            return self._settings

    def changed(self) -> None:
        """Read the file again at the next use, e.g. after it was written."""
        with self._lock:
            self._checked = -math.inf
            self._state = None

    def set_value(self, path: str, value: Any) -> AEOZdashSettings:
        """Change one setting and store it.

        Args:
            path: The setting, ``/``-separated, e.g. ``plan/color``.
            value: Its new value.

        Returns:
            The settings after the change.

        Raises:
            AEOZdashConfigError: The setting does not exist, the value is not valid, or the
                file can not be written.
        """
        file = config_file()
        with self._write_lock:
            settings, invalid = _read_for_change(file)
            changed = settings.model_copy(deep=True)
            try:
                changed.set_nested_value(path, value)
            except (KeyError, IndexError, TypeError, ValueError) as e:
                raise AEOZdashConfigError(
                    N_("Can not set {setting} of the AEOZdash configuration: {error}"),
                    setting=path,
                    error=e,
                ) from e
            try:
                if invalid is not None:
                    _keep_invalid(file, invalid)
                return _write(file, changed)
            finally:
                self.changed()

    def replace(self, content: Union[str, bytes]) -> AEOZdashSettings:
        """Replace the configuration by the text of a file, e.g. an upload or an edit.

        Args:
            content: The JSON text.

        Returns:
            The new settings.

        Raises:
            AEOZdashConfigError: The text is not a valid AEOZdash configuration, or the file
                can not be written; the configuration is unchanged.
        """
        settings = parse_config(content)
        file = config_file()
        with self._write_lock:
            _, invalid = _read_for_change(file)
            try:
                if invalid is not None:
                    _keep_invalid(file, invalid)
                return _write(file, settings)
            finally:
                self.changed()

    def reset(self) -> None:
        """Remove the file: the defaults apply. A file that is not valid is moved aside.

        Raises:
            AEOZdashConfigError: The file can not be read or removed.
        """
        file = config_file()
        with self._write_lock:
            _, invalid = _read_for_change(file)
            try:
                if invalid is not None:
                    _keep_invalid(file, invalid)
                file.unlink(missing_ok=True)
            except OSError as e:
                raise AEOZdashConfigError(
                    N_("Can not remove the AEOZdash configuration {file}: {error}"),
                    file=file,
                    error=e,
                ) from e
            finally:
                self.changed()

    def file_content(self) -> tuple[Optional[str], Optional[AEOZdashConfigError]]:
        """The text of the file as it is, and why it is not used, for the Admin page.

        Returns:
            The text, None without a file; the error if the file can not be read or is not
            valid, else None.
        """
        file = config_file()
        try:
            with file.open("rb") as handle:
                content = handle.read(CONFIG_MAX_BYTES + 1)
        except FileNotFoundError:
            return None, None
        except OSError as e:
            return None, AEOZdashConfigError(
                N_("Can not read the AEOZdash configuration {file}: {error}"), file=file, error=e
            )
        text = content.decode("utf-8", errors="replace")
        try:
            parse_config(content)
        except AEOZdashConfigError as e:
            return text, e
        return text, None


#: The AEOZdash configuration of this AEOZdash.
AEOZDASH_CONFIG = AEOZdashConfig()

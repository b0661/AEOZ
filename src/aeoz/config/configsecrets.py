"""Keep secrets out of REST API responses.

The configuration holds credentials such as access tokens and API keys of forecast and
price providers or a Home Assistant long-lived token. The REST API has no
authentication, so it must never hand them out: every configuration response is
redacted, and a masked value that comes back (AEOZdash export/import, a client that
writes back what it read) leaves the stored secret unchanged.

Secrets are set through environment variables, the configuration file or a PUT with
the real value.
"""

import json
import os
import re
import stat
from pathlib import Path
from typing import Any

from loguru import logger

from aeoz.config.configabc import is_home_assistant_addon

SECRETS_DIR_ENV = "AEOZ_SECRETS_DIR"
# The directory a former process read, inherited at a restart of EOS.
_SECRETS_READ_ENV = "AEOZ_SECRETS_DIR_READ"
# The names of the files a former process read.
_NAMES_READ_ENV = "AEOZ_SECRETS_NAMES_READ"
DEFAULT_SECRETS_DIR = Path("/run/secrets")
ADDON_OPTIONS_FILE = Path("/data/options.json")

# Only settings (AEOZ_<group>__<name>), not e.g. AEOZ_DATA_DIR. Same pattern as in config.yaml.
SETTING_NAME = re.compile(r"AEOZ_[A-Z0-9_]+__[A-Z0-9_]+")

# Named like a setting, but AEOZdash reads it from the environment only.
ENVIRONMENT_ONLY = frozenset({"AEOZ_SERVER__AEOZDASH_SESSKEY"})


MASK = "***"
EXPORT_SECRETS_ENV = "AEOZ_CONFIG_EXPORT_SECRETS"

_SECRET_NAMES = {
    "token",
    "access_token",
    "api_key",
    "apikey",
    "password",
    "passwd",
    "secret",
    "dsn",
    "sesskey",
    "eosdash_sesskey",
}
_SECRET_SUFFIXES = ("_token", "_password", "_secret", "_api_key", "_apikey", "_sesskey")
_SECRET_URL_NAMES = {"notify_url"}
_ADDRESS_NAMES = ("base_url", "host")
_URL_SCHEME = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]{0,30}")
_DSN_PASSWORDS = (
    re.compile(r"^([a-zA-Z][a-zA-Z0-9+.-]*://[^:/@]*:)([^@]*)(?=@)"),
    re.compile(r"([?&](?:password|pwd)=)([^&#]*)", re.IGNORECASE),
    re.compile(r"(?<!\S)((?:password|pwd)\s*=\s*)('(?:\\.|[^'\\])*'|\S+)", re.IGNORECASE),
)


def is_secret_key(name: str) -> bool:
    """Tell whether a configuration key names a secret.

    Args:
        name (str): The configuration key, e.g. ``access_token``.

    Returns:
        bool: True if the key is a secret name or ends with a secret suffix.
    """
    lowered = str(name).lower()
    return lowered in _SECRET_NAMES or lowered.endswith(_SECRET_SUFFIXES)


def _split_url(value: str) -> tuple[str, str]:
    """Split a URL into its scheme and remaining text."""
    scheme, separator, rest = value.partition("://")
    if separator and _URL_SCHEME.fullmatch(scheme):
        return scheme + separator, rest
    return "", value


def _is_url(key: str, value: Any) -> bool:
    """Return whether a non-secret setting contains a URL."""
    return (
        isinstance(value, str)
        and not is_secret_key(key)
        and (key.lower().endswith("url") or _split_url(value)[0] != "")
    )


def mask_value(key: str, value: Any) -> Any:
    """Mask a secret value, preserving empty values and non-password parts of DSNs.

    Args:
        key (str): The configuration key of the value.
        value (Any): The secret value.

    Returns:
        Any: The value unchanged if empty, the DSN with its passwords masked, or ``MASK``.
    """
    if value is None or value == "":
        return value
    if _is_url(key, value):
        if key.lower() in _SECRET_URL_NAMES:
            return f"{'https' if value.lower().startswith('https:') else 'http'}://{MASK}"
        scheme, rest = _split_url(value)
        if "@" in "".join(re.split(r"[?#]", rest, maxsplit=1)[1:]):
            return f"{scheme}{MASK}"
        _, separator, host = rest.rpartition("@")
        address = re.split(r"[?#]", host, maxsplit=1)[0]
        query = "" if address == host else f"?{MASK}"
        return f"{scheme}{MASK + separator if separator else ''}{address}{query}"
    if key.lower() == "dsn" and isinstance(value, str):
        for pattern in _DSN_PASSWORDS:
            value = pattern.sub(lambda match: match.group(1) + MASK, value)
        return value
    return MASK


def redact(obj: Any, shared: bool = False) -> Any:
    """Copy a JSON-like structure with every secret value masked.

    Args:
        obj (Any): A JSON-like structure of dicts, lists and values.

    Returns:
        Any: A copy of ``obj`` with the values of secret keys masked.
    """
    if isinstance(obj, dict):
        return {
            key: (
                mask_value(key, value)
                if (is_secret_key(key) or (shared and _is_url(key, value)))
                and not isinstance(value, (dict, list))
                else redact(value, shared)
            )
            for key, value in obj.items()
        }
    if isinstance(obj, list):
        return [redact(item, shared) for item in obj]
    return obj


def is_masked(key: str, value: Any) -> bool:
    """Check whether a secret value is the placeholder emitted by the API.

    Args:
        key (str): The configuration key of the value.
        value (Any): The value to check.

    Returns:
        bool: True if the value is ``MASK`` or a DSN with a masked password.
    """
    return value == MASK or (
        key.lower() == "dsn"
        and isinstance(value, str)
        and any(
            match.group(2) == MASK
            for pattern in _DSN_PASSWORDS
            for match in pattern.finditer(value)
        )
    )


def strip_masked(obj: Any) -> Any:
    """Copy a JSON-like structure without the secret entries whose value is still masked.

    Used for configuration imports: a masked value that comes back keeps the stored secret.

    Args:
        obj (Any): A JSON-like structure of dicts, lists and values.

    Returns:
        Any: A copy of ``obj`` without the masked secret entries.
    """
    if isinstance(obj, dict):
        result = {}
        for key, value in obj.items():
            if _is_masked_secret(key, value):
                continue
            result[key] = strip_masked(value)
        return result
    if isinstance(obj, list):
        return [strip_masked(item) for item in obj]
    return obj


def _is_masked_secret(key: str, value: Any) -> bool:
    """Return whether the value is a masked secret or shared URL."""
    if _is_url(key, value):
        rest = _split_url(value)[1]
        return rest == MASK or rest.startswith(f"{MASK}@") or rest.endswith(f"?{MASK}")
    return is_secret_key(key) and is_masked(key, value)


def export_secrets_enabled() -> bool:
    """Return whether full configuration backups are enabled in the environment."""
    return os.environ.get(EXPORT_SECRETS_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def _has_other_address(obj: dict[str, Any], current: dict[str, Any]) -> bool:
    """Return whether a config section names a different host or base URL."""
    for key in _ADDRESS_NAMES:
        address, known = obj.get(key), current.get(key)
        if not isinstance(address, str) or not address:
            continue
        if _is_masked_secret(key, address):
            known = mask_value(key, known)
        if not isinstance(known, str) or address.rstrip("/").lower() != known.rstrip("/").lower():
            return True
    return False


def restore_masked(
    obj: dict[str, Any],
    current: dict[str, Any],
    unsaved: list[dict[str, Any]],
    path: str = "",
    addresses: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Restore masked secrets only when their current destination still matches."""
    addresses = addresses or {}
    other_address = _has_other_address(obj, current) or _has_other_address(addresses, current)
    result: dict[str, Any] = {}
    missing: list[str] = []
    for key, value in obj.items():
        key_path = f"{path}/{key}" if path else key
        if _is_masked_secret(key, value):
            secret = current.get(key)
            if (
                not secret
                or mask_value(key, secret) != value
                or (other_address and is_secret_key(key))
            ):
                missing.append(key_path)
            elif all(source.get(key) != secret for source in unsaved):
                result[key] = secret
        elif isinstance(value, dict):
            member, address = current.get(key), addresses.get(key)
            result[key], nested_missing = restore_masked(
                value,
                member if isinstance(member, dict) else {},
                [below for source in unsaved if isinstance((below := source.get(key)), dict)],
                key_path,
                address if isinstance(address, dict) else {},
            )
            missing.extend(nested_missing)
        else:
            result[key] = strip_masked(value)
    return result, missing


def _has_broken_secret(key: str, value: Any) -> bool:
    """Look for a secret with a line break, also in the settings of a group."""
    if isinstance(value, dict):
        return any(_has_broken_secret(str(name), item) for name, item in value.items())
    if isinstance(value, list):
        return any(_has_broken_secret(key, item) for item in value)
    # The added character makes a line break at the end count, too.
    return isinstance(value, str) and is_secret_key(key) and len(f"{value}.".splitlines()) > 1


def _is_usable(name: str, value: str) -> bool:
    """Check a value. A secret with a line break would be in the error message of a request."""
    if not value or "\0" in value:
        return False
    key = name.rpartition("__")[2]
    try:
        group = json.loads(value)
    except (ValueError, RecursionError):
        group = None
    return not _has_broken_secret(key, value) and not _has_broken_secret(key, group)


def _set_environment(name: str, value: str, origin: str) -> None:
    """Set the environment variable of a setting. The value is never logged.

    Args:
        name (str): Name of the environment variable, in upper or lower case.
        value (str): Value of the setting.
        origin (str): Where the value comes from, for the log.
    """
    # EOS ignores the case of the names: another spelling would compete with this one.
    for other in [key for key in os.environ if key.upper() == name.upper()]:
        del os.environ[other]
    os.environ[name.upper()] = value
    logger.info(f"Environment variable {name.upper()} is set from {origin}.")


def load_secret_files() -> list[str]:
    """Set the environment variables of the settings in secret files, e.g. Docker secrets.

    Each file in the directory ``AEOZ_SECRETS_DIR`` (default ``/run/secrets``) that has the name of
    the environment variable of a setting provides its value. It overrides that variable.

    Returns:
        list[str]: The names of the environment variables that were set.
    """
    configured = os.environ.get(SECRETS_DIR_ENV)
    directory = Path(configured) if configured else DEFAULT_SECRETS_DIR
    names: list[str] = []
    try:
        files = sorted(directory.iterdir())
    except OSError as ex:
        if os.environ.get(_SECRETS_READ_ENV) == str(directory):
            # After a restart as another user the values are inherited.
            logger.debug(f"Secret files in '{directory}' are not read again: {ex.strerror}.")
        elif configured:
            logger.error(f"Secret files in '{directory}' cannot be read: {ex.strerror}.")
        return names
    os.environ[_SECRETS_READ_ENV] = str(directory)
    read_before = os.environ.get(_NAMES_READ_ENV, "").split()
    for file in files:
        if not SETTING_NAME.fullmatch(file.name.upper()):
            continue
        try:
            if not stat.S_ISREG(file.stat().st_mode):
                # Reading e.g. a named pipe would block the start.
                logger.error(f"Secret file '{file}' is ignored: it is not a file.")
                continue
            # Editors on Windows can add a byte order mark.
            value = file.read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeDecodeError) as ex:
            if file.name.upper() in read_before:
                # After a restart as another user the value is inherited.
                logger.debug(f"Secret file '{file}' is not read again: {type(ex).__name__}.")
            else:
                logger.error(f"Secret file '{file}' cannot be read: {type(ex).__name__}.")
            continue
        if not _is_usable(file.name, value):
            logger.error(
                f"Secret file '{file}' is ignored: it is empty, not a text file, or a secret with "
                "more than one line."
            )
            continue
        _set_environment(file.name, value, f"the secret file '{file}'")
        names.append(file.name.upper())
    os.environ[_NAMES_READ_ENV] = " ".join(sorted({*read_before, *names}))
    return names


def load_addon_options() -> list[str]:
    """Set the environment variables of the option ``env`` of the Home Assistant add-on.

    Returns:
        list[str]: The names of the environment variables that were set.
    """
    names: list[str] = []
    if not is_home_assistant_addon():
        return names
    try:
        options: Any = json.loads(ADDON_OPTIONS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return names
    except (OSError, ValueError) as ex:
        logger.error(f"Add-on options cannot be read: {type(ex).__name__}.")
        return names
    entries = options.get("env") if isinstance(options, dict) else None
    for number, entry in enumerate(entries if isinstance(entries, list) else [], start=1):
        name = entry.get("name") if isinstance(entry, dict) else None
        value = entry.get("value") if isinstance(entry, dict) else None
        if (
            not isinstance(name, str)
            or not SETTING_NAME.fullmatch(name)
            or not isinstance(value, str)
            or not _is_usable(name, value.strip())
        ):
            # Without the entry: a token may be in the wrong field.
            logger.error(f"Entry {number} of the add-on option 'env' is ignored: it is not valid.")
            continue
        _set_environment(name, value.strip(), "the add-on options")
        names.append(name)
    return names


def overridden_secrets(file: Any, higher: Any, path: str = "") -> list[str]:
    """Return the paths of the secrets in the configuration file that another source overrides.

    Args:
        file (Any): Settings of the configuration file.
        higher (Any): Settings of the source with the higher priority, e.g. the environment.
        path (str): Path of both in the configuration.

    Returns:
        list[str]: The configuration paths, e.g. ``elecprice/tibber/access_token``.
    """
    if not isinstance(file, dict) or not isinstance(higher, dict):
        return []
    paths: list[str] = []
    for key in file.keys() & higher.keys():
        key_path = f"{path}/{key}" if path else str(key)
        if is_secret_key(key):
            if mask_value(key, file[key]) != file[key]:
                paths.append(key_path)
        else:
            paths += overridden_secrets(file[key], higher[key], key_path)
    return sorted(paths)

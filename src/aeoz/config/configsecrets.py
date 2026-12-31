"""Keep secrets out of REST API responses.

The configuration holds credentials such as access tokens and API keys of forecast and
price providers or a Home Assistant long-lived token. The REST API has no
authentication, so it must never hand them out: every configuration response is
redacted, and a masked value that comes back (AEOZdash export/import, a client that
writes back what it read) leaves the stored secret unchanged.

Secrets are set through environment variables, the configuration file or a PUT with
the real value.
"""

import os
import re
from typing import Any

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

"""Environment variables that the configuration no longer reads.

An environment variable of a setting that was moved or removed is ignored without notice: the
configuration file is migrated (``configmigrate``), the environment can not be. The functions
here name such variables, so that the application can warn about them at startup.

Two kinds of variables are found:

- ``AEOZ_...`` variables of settings that a configuration migration moves or drops
  (``MIGRATION_MAP``), as long as their old path is no longer a setting. A new migration entry
  covers its variable without further work.
- Variables with a prefix that was renamed (``RENAMED_ENVIRONMENT_PREFIXES``), e.g. ``EOS_...``
  of the parent project.
"""

from collections.abc import Mapping
from typing import Any, Optional, get_args, get_origin

from aeoz.config.configmigrate import MIGRATION_MAP, _unwrap_model_type
from aeoz.core.pydantic import BaseModel

#: Prefix and nesting delimiter of the environment variables of the settings.
ENVIRONMENT_PREFIX = "AEOZ_"
ENVIRONMENT_DELIMITER = "__"

#: Prefixes of environment variables that were renamed: old prefix -> new prefix.
RENAMED_ENVIRONMENT_PREFIXES: dict[str, str] = {
    # The parent project and AEOZ before 0.3.2.
    "EOS_": "AEOZ_",
}


def environment_variable(path: str) -> str:
    """Return the environment variable of a setting.

    Args:
        path (str): The '/'-separated path of the setting, e.g. ``server/aeoz/port``.

    Returns:
        str: The name of its environment variable, e.g. ``AEOZ_SERVER__AEOZ__PORT``.
    """
    return ENVIRONMENT_PREFIX + ENVIRONMENT_DELIMITER.join(path.strip("/").split("/")).upper()


def is_settings_path(model: type[BaseModel], path: str) -> bool:
    """Tell whether a path names a setting of a settings model.

    A path below a setting that is no model, e.g. a key of a dictionary setting, counts as a
    setting.

    Args:
        model (type[BaseModel]): The settings model, e.g. ``SettingsEOS``.
        path (str): The '/'-separated path.

    Returns:
        bool: True if the path is a setting of the model.
    """
    current: Optional[type[BaseModel]] = model
    for part in path.strip("/").split("/"):
        if current is None:
            return True
        field = current.model_fields.get(part)
        if field is None:
            return False
        current = _model_of(field.annotation)
    return True


def _model_of(annotation: Any) -> Optional[type[BaseModel]]:
    """Return the settings model of a field, or None for a value or a container of values."""
    if get_origin(annotation) in (dict, list, tuple, set) or (
        get_origin(annotation) is not None
        and any(get_origin(arg) in (dict, list) for arg in get_args(annotation))
    ):
        return None
    return _unwrap_model_type(annotation)


def outdated_environment_variables(environ: Mapping[str, str], model: type[BaseModel]) -> list[str]:
    """Return a warning for each set environment variable that the configuration ignores.

    Args:
        environ (Mapping[str, str]): The environment, e.g. ``os.environ``.
        model (type[BaseModel]): The settings model, e.g. ``SettingsEOS``.

    Returns:
        list[str]: One message per variable, sorted by variable name.
    """
    names = {name.upper(): name for name in environ}
    messages: dict[str, str] = {}

    # The most specific entry decides, e.g. ``eosdash/plan`` (moved) before ``eosdash`` (dropped).
    for old_path, mapping in sorted(MIGRATION_MAP.items(), key=lambda item: len(item[0])):
        if is_settings_path(model, old_path):
            continue
        old_variable = environment_variable(old_path)
        new_path = mapping[0] if isinstance(mapping, tuple) else mapping
        for upper, name in names.items():
            if upper == old_variable:
                suffix = ""
            elif upper.startswith(old_variable + ENVIRONMENT_DELIMITER):
                suffix = upper[len(old_variable) :]
            else:
                continue
            if new_path is None:
                messages[name] = (
                    f"Environment variable '{name}' is ignored: its setting was removed."
                )
            else:
                messages[name] = (
                    f"Environment variable '{name}' is ignored: its setting moved, use "
                    f"'{environment_variable(new_path)}{suffix}' instead."
                )

    for old_prefix, new_prefix in RENAMED_ENVIRONMENT_PREFIXES.items():
        for upper, name in names.items():
            if upper.startswith(old_prefix) and name not in messages:
                messages[name] = (
                    f"Environment variable '{name}' is ignored: the prefix '{old_prefix}' was "
                    f"renamed, use '{new_prefix}{name[len(old_prefix) :]}' instead."
                )

    return [messages[name] for name in sorted(messages)]

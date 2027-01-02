"""Atomic persistence for server-local PV module definitions."""

from __future__ import annotations

import json
import os
import threading
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

from aeoz.core.coreabc import get_config

if TYPE_CHECKING:
    from aeoz.prediction.pvmodule import PVModuleEntry

_STORE_VERSION = 1
_STORE_CREATION_LOCK = threading.Lock()


class PVModuleStore:
    """Thread-safe, atomic storage for module entries in the AEOZ data directory."""

    def __init__(self, path: Path) -> None:
        """Create a store at ``path``.

        Args:
            path: JSON file in the server's data directory.
        """
        self.path = path
        self._lock = threading.RLock()

    def _read(self) -> dict[str, PVModuleEntry]:
        from aeoz.prediction.pvmodule import PVModuleEntry

        if not self.path.exists():
            return {}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
            if payload.get("version") != _STORE_VERSION or not isinstance(
                payload.get("modules"), list
            ):
                raise ValueError("Unsupported local PV module store format.")
            entries = [PVModuleEntry.model_validate(row) for row in payload["modules"]]
        except (
            AttributeError,
            OSError,
            UnicodeDecodeError,
            json.JSONDecodeError,
            TypeError,
            ValueError,
        ) as exc:
            raise ValueError(
                f"Local PV module store {self.path.name} is unreadable: {exc}"
            ) from exc
        by_name = {entry.identifier: entry for entry in entries}
        if len(by_name) != len(entries):
            raise ValueError(f"Local PV module store {self.path.name} has duplicate identifiers.")
        return by_name

    def entries(self) -> list[PVModuleEntry]:
        """Return all local entries in identifier order."""
        with self._lock:
            entries = self._read()
            return [entries[name] for name in sorted(entries)]

    def get(self, identifier: str) -> PVModuleEntry:
        """Return one local entry.

        Raises:
            KeyError: If the local entry does not exist.
        """
        with self._lock:
            try:
                return self._read()[identifier]
            except KeyError:
                raise KeyError(f"Local PV module '{identifier}' was not found.") from None

    def _write(self, entries: dict[str, PVModuleEntry]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        payload = {
            "version": _STORE_VERSION,
            "modules": [
                entries[name].model_dump(mode="json", exclude_none=False)
                for name in sorted(entries)
            ],
        }
        try:
            temporary.write_text(json.dumps(payload, indent=1), encoding="utf-8")
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def save(
        self,
        entry: PVModuleEntry,
        *,
        replace: bool = False,
        require_existing: bool = False,
    ) -> PVModuleEntry:
        """Add or replace one local entry and persist it atomically.

        Raises:
            KeyError: If replacement requires an entry that no longer exists.
            ValueError: If the entry already exists and replacement was not requested.
        """
        with self._lock:
            entries = self._read()
            if require_existing and entry.identifier not in entries:
                raise KeyError(f"Local PV module '{entry.identifier}' was not found.")
            if entry.identifier in entries and not replace:
                raise ValueError(f"Local PV module '{entry.identifier}' already exists.")
            entries[entry.identifier] = entry
            self._write(entries)
        return entry

    def delete(self, identifier: str) -> PVModuleEntry:
        """Delete one local entry and return it.

        Raises:
            KeyError: If the local entry does not exist.
        """
        with self._lock:
            entries = self._read()
            try:
                removed = entries.pop(identifier)
            except KeyError:
                raise KeyError(f"Local PV module '{identifier}' was not found.") from None
            self._write(entries)
            return removed


@cache
def _pv_module_store(path: Path) -> PVModuleStore:
    """Return the process-wide store for ``path``."""
    return PVModuleStore(path)


def get_pv_module_store() -> PVModuleStore:
    """Return the local PV module store for the configured AEOZ data directory."""
    path = Path(get_config().general.data_folder_path) / "pv_modules.json"
    with _STORE_CREATION_LOCK:
        return _pv_module_store(path)

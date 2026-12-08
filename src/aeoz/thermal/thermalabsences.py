"""Persistent store for reported absences set at run time (REST), merged into the presence forecast.

Entries survive a restart (JSON file in the EOS data folder, atomic replace). They are combined with
``presence.absences`` from the configuration and with absences sent in a plan request. A running
absence is never deleted by "back home": its end is set to now, so it keeps being excluded from
learning while it lies inside the history window.
"""

import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from loguru import logger

from aeoz.core.pydantic import BaseModel, ConfigDict, Field, model_validator
from aeoz.prediction.presence import PresenceAbsence
from aeoz.utils.datetimeutil import DateTime, Duration, to_datetime

MAX_ENTRIES = 64


def _instant(value: datetime) -> DateTime:
    """Return an aware moment as UTC, so that comparisons use elapsed time.

    Two aware times in the repeated autumn hour share their wall clock and their zone; Python
    compares them by wall clock. Their timestamps tell them apart (the fold is kept).
    """
    return to_datetime(value.timestamp(), in_timezone="UTC")


class AbsenceInput(BaseModel):
    """Body of a new or replaced absence. ``start`` defaults to now, ``end`` None = until revoked."""

    model_config = ConfigDict(extra="forbid")
    start: datetime | None = None
    end: datetime | None = None
    zone_ids: list[str] = Field(default_factory=list, max_length=16)
    label: str | None = Field(default=None, max_length=80)


class AbsenceRecord(BaseModel):
    """One stored absence; bounds are timezone-aware."""

    model_config = ConfigDict(extra="forbid")
    id: str
    start: datetime
    end: datetime | None = None
    zone_ids: list[str] = Field(default_factory=list, max_length=16)
    label: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def validate_period(self) -> "AbsenceRecord":
        """Aware bounds and a positive period."""
        if self.start.tzinfo is None or (self.end is not None and self.end.tzinfo is None):
            raise ValueError("Stored absence bounds must be timezone aware")
        if self.end is not None and _instant(self.end) <= _instant(self.start):
            raise ValueError("Absence end must be after its start")
        return self

    def as_absence(self) -> PresenceAbsence:
        """Convert to the object the presence forecast understands."""
        return PresenceAbsence(
            start=self.start, end=self.end, zone_ids=list(self.zone_ids), label=self.label
        )

    def active_at(self, now: datetime) -> bool:
        """True while the absence is running."""
        instant = _instant(now)
        return _instant(self.start) <= instant and (
            self.end is None or instant < _instant(self.end)
        )


class AbsenceStore:
    """Thread-safe JSON store; every change is written before it is reported."""

    def __init__(self, path: Path, timezone_name: str, history_days: int = 89) -> None:
        self.path = Path(path)
        self.timezone_name = timezone_name
        self._retention_days = history_days + 2
        self._lock = threading.Lock()

    # -- helpers -------------------------------------------------------------------------
    def _aware(self, value: datetime) -> datetime:
        if value.tzinfo is not None:
            return value
        # A naive time is wall-clock time of the installation; in the repeated autumn hour it
        # means the first occurrence (fold 0).
        return to_datetime(value.isoformat(), in_timezone=self.timezone_name).replace(fold=0)

    def local(self, value: datetime) -> str:
        """Return ``value`` as ISO 8601 text in the zone of the installation."""
        return to_datetime(value, in_timezone=self.timezone_name).isoformat()

    def _read(self) -> list[AbsenceRecord]:
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            return [AbsenceRecord.model_validate(row) for row in raw["absences"]]
        except (
            Exception
        ) as exc:  # a damaged file must never stop planning, nor be overwritten silently
            backup = self.path.with_name(
                self.path.name + f".damaged-{int(to_datetime().timestamp())}"
            )
            os.replace(self.path, backup)
            logger.error(
                f"Absence store unreadable ({exc}); moved to {backup.name}, starting empty"
            )
            return []

    def _write(self, rows: list[AbsenceRecord], now: datetime) -> None:
        # Whole local calendar days, also across a daylight saving change.
        local_now = to_datetime(_instant(now), in_timezone=self.timezone_name)
        cutoff = _instant(local_now.subtract(days=self._retention_days))
        rows = [r for r in rows if r.end is None or _instant(r.end) > cutoff]
        if len(rows) > MAX_ENTRIES:
            raise ValueError(f"At most {MAX_ENTRIES} stored absences")
        payload = {"version": 1, "absences": [json.loads(r.model_dump_json()) for r in rows]}
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def _record(self, body: AbsenceInput, now: datetime, ident: str) -> AbsenceRecord:
        start = self._aware(body.start) if body.start is not None else now
        end = self._aware(body.end) if body.end is not None else None
        return AbsenceRecord(
            id=ident, start=start, end=end, zone_ids=body.zone_ids, label=body.label
        )

    # -- public API ------------------------------------------------------------------------
    def entries(self) -> list[AbsenceRecord]:
        """All stored entries, oldest first."""
        with self._lock:
            return sorted(self._read(), key=lambda r: _instant(r.start))

    def planning_absences(self) -> tuple[PresenceAbsence, ...]:
        """Entries as presence absences for the planner."""
        return tuple(r.as_absence() for r in self.entries())

    def add(self, body: AbsenceInput, now: datetime | None = None) -> AbsenceRecord:
        """Store a new absence and return it with its id.

        Args:
            body: The reported absence.
            now: Time of the report; None reads the clock.

        Returns:
            The stored record.

        Raises:
            ValueError: The absence is invalid or the store is full.
        """
        now = now or to_datetime(in_timezone="UTC")
        with self._lock:
            rows = self._read()
            record = self._record(body, now, uuid.uuid4().hex[:12])
            rows.append(record)
            self._write(rows, now)
            return record

    def replace(self, ident: str, body: AbsenceInput, now: datetime | None = None) -> AbsenceRecord:
        """Create or replace the entry with this id (idempotent for clients that keep their own id).

        Args:
            ident: Id of the absence.
            body: The reported absence.
            now: Time of the report; None reads the clock.

        Returns:
            The stored record.

        Raises:
            ValueError: The absence is invalid or the store is full.
        """
        now = now or to_datetime(in_timezone="UTC")
        with self._lock:
            rows = [r for r in self._read() if r.id != ident]
            record = self._record(body, now, ident)
            rows.append(record)
            self._write(rows, now)
            return record

    def revoke(self, ident: str, now: datetime | None = None) -> AbsenceRecord | None:
        """Back home: end a running entry now (kept for learning); delete a future or just-reported one.

        Args:
            ident: Id of the absence.
            now: Time of the revocation; None reads the clock.

        Returns:
            The ended record, None if no absence has this id.
        """
        now = now or to_datetime(in_timezone="UTC")
        instant = _instant(now)
        with self._lock:
            rows = self._read()
            target = next((r for r in rows if r.id == ident), None)
            if target is None:
                return None
            if _instant(target.start) > instant - Duration(
                seconds=60
            ):  # not yet running (or only just reported): nothing to keep
                rows.remove(target)
            elif target.end is None or _instant(target.end) > instant:
                # Started at least a minute ago, so the new end lies after the start.
                target = target.model_copy(update={"end": now})
                rows = [target if r.id == ident else r for r in rows]
            self._write(rows, now)
            return target

    def back_home(self, now: datetime | None = None) -> list[AbsenceRecord]:
        """End every running absence now."""
        now = now or to_datetime(in_timezone="UTC")
        ended = []
        for record in self.entries():
            if record.active_at(now):
                result = self.revoke(record.id, now)
                if result is not None:
                    ended.append(result)
        return ended

    def summary(self, now: datetime | None = None) -> dict:
        """Entries plus the running and the next one, in the installation's time zone."""
        now = now or to_datetime(in_timezone="UTC")
        rows = self.entries()
        active = next((r for r in rows if r.active_at(now)), None)
        upcoming = next((r for r in rows if _instant(r.start) > _instant(now)), None)

        def local(record: AbsenceRecord | None) -> dict[str, Any] | None:
            if record is None:
                return None
            data = json.loads(record.model_dump_json())
            data["start"] = self.local(record.start)
            data["end"] = self.local(record.end) if record.end else None
            return data

        return {
            "now": self.local(now),
            "timezone": self.timezone_name,
            "active": local(active),
            "next": local(upcoming),
            "absences": [local(r) for r in rows],
        }

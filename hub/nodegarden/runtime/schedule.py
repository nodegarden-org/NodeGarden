"""Honest Sleep Schedule and nominal contact projections.

This domain helper deliberately knows nothing about liveness thresholds,
grace, offline multipliers, Desired Config, or browser clocks.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal


SleepSchedule = Literal["expected", "not_expected", "unknown"]
SleepPhase = Literal["awake", "sleeping", "unknown"]


@dataclass(frozen=True)
class ExpectedContactSchedule:
    sleep_schedule: SleepSchedule
    sleep_phase: SleepPhase
    expected_contact_interval_seconds: int | None
    next_expected_contact_at: datetime | None


def _utc(value: datetime | str | None) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    elif isinstance(value, datetime):
        parsed = value
    else:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(timezone.utc)


def derive_expected_contact_schedule(
    *,
    power_policy: str | None,
    runtime_mode: str | None,
    sleep_phase: str | None,
    periodic_scheduler_supported: bool = False,
    nominal_interval_seconds: int | None = None,
    contact_anchor_at: datetime | str | None = None,
) -> ExpectedContactSchedule:
    """Project only scheduler facts that the runtime can actually prove."""
    phase: SleepPhase = (
        sleep_phase if sleep_phase in ("awake", "sleeping") else "unknown"
    )

    if power_policy == "wired" and runtime_mode == "continuous":
        return ExpectedContactSchedule("not_expected", phase, None, None)

    if power_policy in ("battery", "backup") and not periodic_scheduler_supported:
        return ExpectedContactSchedule("unknown", "unknown", None, None)

    periodic_mode = runtime_mode in ("sleep_cycle", "conservation")
    periodic_power = power_policy in ("battery", "backup")
    if not (periodic_scheduler_supported and periodic_mode and periodic_power):
        return ExpectedContactSchedule("unknown", phase, None, None)

    interval = (
        nominal_interval_seconds
        if isinstance(nominal_interval_seconds, int)
        and not isinstance(nominal_interval_seconds, bool)
        and nominal_interval_seconds > 0
        else None
    )
    anchor = _utc(contact_anchor_at)
    next_contact = (
        anchor + timedelta(seconds=interval)
        if anchor is not None and interval is not None
        else None
    )
    return ExpectedContactSchedule("expected", phase, interval, next_contact)

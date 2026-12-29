"""The Alpha Settings product contract — one authority for what a user may change.

Settings Pass 1 froze a small, explicit inventory. The split below is
load-bearing product truth, not a convenience table:

  * A USER-CONFIGURABLE key has a strict validator, a real runtime consumer and
    documented apply timing. Changing it changes what the hub does.
  * An INTERNAL key stays seeded for compatibility but steers nothing a user can
    observe. PATCH refuses it rather than storing a write that means nothing —
    an inert writable setting is a lie the UI would faithfully repeat.

Adding a row to hub_settings does NOT make it a product control: it has to be
named here first. That is deliberate. A future backend key must survive a
product decision before it can reach the Settings surface.

See docs/frontend/SETTINGS_CONTRACT.md for the frozen product contract this
module encodes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

# The renderer's real capability. ffmpeg is invoked with `scale=W:H` built from
# this string, and TimelapseRenderer._settings() silently falls back to
# 1280x720 for anything else — so the API must never store a value outside the
# set, or a stored setting would quietly not be the setting in effect.
TIMELAPSE_RESOLUTIONS = ("640x480", "1280x720", "1920x1080")


@dataclass(frozen=True)
class SettingSpec:
    """One user-configurable setting and everything the API needs to guard it."""

    key: str
    validate: Callable[[object], bool]
    constraint: str
    surface: str  # "standard" | "advanced"


def _strict_int(low: int, high: int) -> Callable[[object], bool]:
    """An inclusive integer range that refuses every look-alike.

    Python's bool is a subclass of int, so a naive `isinstance(v, int)` accepts
    `true` and stores 1 as a day count. Floats and numeric strings arrive with
    their own types intact from the request model, so rejecting them is a type
    check rather than a parse. The API never relies on the frontend for this.
    """

    def check(value: object) -> bool:
        if isinstance(value, bool) or not isinstance(value, int):
            return False
        return low <= value <= high

    return check


def _strict_bool(value: object) -> bool:
    return isinstance(value, bool)


def _timelapse_resolution(value: object) -> bool:
    return isinstance(value, str) and value in TIMELAPSE_RESOLUTIONS


# ── Standard surface ───────────────────────────────────────────
#
# Retention bounds are deliberately not symmetrical. Snapshots are the storage
# hog (~10 MB/day/camera) and cap at a year; rendered MP4s are small, so the
# timelapse window may run far longer without threatening the card. Neither
# accepts a "keep forever" sentinel — 0 and -1 are simply invalid, so no caller
# can mistake an unset value for an infinite one.

_SPECS: tuple[SettingSpec, ...] = (
    SettingSpec(
        key="global_notifications_enabled",
        validate=_strict_bool,
        constraint="must be true or false",
        surface="standard",
    ),
    SettingSpec(
        key="snapshot_retention_days",
        validate=_strict_int(7, 365),
        constraint="must be an integer between 7 and 365 (days)",
        surface="standard",
    ),
    SettingSpec(
        key="timelapse_retention_days",
        validate=_strict_int(7, 3650),
        constraint="must be an integer between 7 and 3650 (days)",
        surface="standard",
    ),
    SettingSpec(
        key="timelapse_fps",
        validate=_strict_int(1, 60),
        constraint="must be an integer between 1 and 60 (frames per second)",
        surface="standard",
    ),
    SettingSpec(
        key="timelapse_resolution",
        validate=_timelapse_resolution,
        constraint="must be one of " + ", ".join(TIMELAPSE_RESOLUTIONS),
        surface="standard",
    ),
    # ── Advanced surface ───────────────────────────────────────
    SettingSpec(
        key="offline_grace_seconds",
        validate=_strict_int(30, 600),
        constraint="must be an integer between 30 and 600 (seconds)",
        surface="advanced",
    ),
    SettingSpec(
        key="multiplier",
        validate=_strict_int(1, 10),
        constraint="must be an integer between 1 and 10 (reporting intervals)",
        surface="advanced",
    ),
    SettingSpec(
        key="calibration_timeout_seconds",
        validate=_strict_int(60, 1800),
        constraint="must be an integer between 60 and 1800 (seconds)",
        surface="advanced",
    ),
)

USER_CONFIGURABLE_SETTINGS: dict[str, SettingSpec] = {s.key: s for s in _SPECS}

# Seeded, readable, and steering nothing the user can change.
#
#   retention_days_raw / retention_days_downsampled
#       InfluxDB retention policies are created once at setup and never
#       reconciled from these rows. Alpha keeps the fixed policies; the keys
#       stay only so an existing database needs no migration.
#   ntp_sync_interval_wired / ntp_sync_interval_battery
#       The hub injects the *wired* value into every config envelope, and the
#       firmware ignores the field entirely — the ESP32 SNTP daemon owns its
#       own poll cadence. Neither key reaches node behavior.
INTERNAL_SETTINGS: dict[str, str] = {
    "retention_days_raw": (
        "InfluxDB retention policies are fixed at setup in Alpha; this value is "
        "kept for compatibility and is not applied at runtime"
    ),
    "retention_days_downsampled": (
        "InfluxDB retention policies are fixed at setup in Alpha; this value is "
        "kept for compatibility and is not applied at runtime"
    ),
    "ntp_sync_interval_wired": (
        "node clock sync is owned by the firmware's SNTP daemon in Alpha; this "
        "value is kept for compatibility and does not change node behavior"
    ),
    "ntp_sync_interval_battery": (
        "node clock sync is owned by the firmware's SNTP daemon in Alpha; this "
        "value is kept for compatibility and does not change node behavior"
    ),
}

# Written by the setup flow, never by a settings PATCH.
SETUP_MANAGED_SETTINGS: dict[str, str] = {
    "first_run_completed_at": "is managed by /api/setup-state/complete",
}

# Media retention is the only pair whose reduction destroys stored files.
MEDIA_RETENTION_KEYS = ("snapshot_retention_days", "timelapse_retention_days")

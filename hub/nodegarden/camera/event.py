"""Normalization for generation-bound Camera capture announcements."""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone


CAPTURE_ID = re.compile(r"^[0-9a-f]{8}:([1-9][0-9]{0,9})$")
MAX_CAPTURE_COUNTER = 0xFFFFFFFF
RESOLUTIONS = {"vga", "svga", "uxga"}
TRIGGER_TYPES = {"scheduled", "manual"}
FORBIDDEN_TARGET_FIELDS = {"url", "path", "port", "host", "hostname", "scheme"}


def normalize_camera_event(payload: object, received_at: datetime) -> dict | None:
    if not isinstance(payload, dict):
        return None
    if FORBIDDEN_TARGET_FIELDS.intersection(payload):
        return None

    generation = payload.get("node_generation")
    capture_id = payload.get("capture_id")
    resolution = payload.get("snapshot_resolution")
    trigger_type = payload.get("trigger_type", "scheduled")
    if not isinstance(generation, str) or not generation or len(generation) > 128:
        return None
    if not isinstance(capture_id, str):
        return None
    match = CAPTURE_ID.fullmatch(capture_id)
    if match is None or int(match.group(1)) > MAX_CAPTURE_COUNTER:
        return None
    if resolution not in RESOLUTIONS:
        return None
    if trigger_type not in TRIGGER_TYPES:
        return None

    relative = payload.get("time_relative") is True
    ts = payload.get("ts")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return None
    if not math.isfinite(float(ts)):
        return None
    if relative:
        captured = received_at
    else:
        try:
            captured = datetime.fromtimestamp(float(ts), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None

    return {
        "node_generation": generation,
        "capture_id": capture_id,
        "snapshot_resolution": resolution,
        "trigger_type": trigger_type,
        "ts": ts,
        "time_relative": relative,
        "captured_at": captured.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }

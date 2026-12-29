"""In-memory session store for analog-scaling captures.

Per (node_id, device_id): holds up to two anchors ("dry", "wet"), each a
captured raw ADC value with its reading time and hub capture time.

State is in-memory only. A hub restart loses uncaptured anchors; nothing
irreversible happens before apply, and apply's result is a normal config
revision. Acceptable for Alpha.
"""

import threading
from datetime import datetime, timezone

ANCHORS = ("dry", "wet")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class AnalogScalingManager:
    def __init__(self):
        self._sessions: dict[tuple[str, str], dict] = {}
        self._lock = threading.Lock()

    def capture(
        self, node_id, device_id, point, raw, reading_time,
        generation_id=None, applied_version=None,
    ):
        """Store a captured anchor. point ∈ {'dry','wet'}."""
        key = (node_id, device_id)
        with self._lock:
            sess = self._sessions.setdefault(key, {})
            if (sess.get("_generation_id") != generation_id
                    or sess.get("_applied_version") != applied_version
                    or (point == "dry" and applied_version is not None)):
                sess.clear()
            if applied_version is not None:
                sess["_applied_version"] = applied_version
            if generation_id is not None:
                sess["_generation_id"] = generation_id
            sess[point] = {
                "raw": raw,
                "reading_time": reading_time,
                "captured_at": _now_iso(),
            }

    def get(self, node_id, device_id, generation_id=None) -> dict | None:
        with self._lock:
            sess = self._sessions.get((node_id, device_id))
            if (
                sess and generation_id is not None
                and sess.get("_generation_id") not in (None, generation_id)
            ):
                return None
            return dict(sess) if sess else None

    def clear(self, node_id, device_id, expected=None) -> bool:
        with self._lock:
            if expected is not None and self._sessions.get((node_id, device_id)) != expected:
                return False
            return self._sessions.pop((node_id, device_id), None) is not None

    def clear_node(self, node_id: str, generation_id: str | None = None) -> int:
        """End every volatile scaling capture for a removed registration."""
        with self._lock:
            keys = [
                key for key, session in self._sessions.items()
                if key[0] == node_id and (generation_id is None
                                          or session.get("_generation_id") in (None, generation_id))
            ]
            for key in keys:
                del self._sessions[key]
            return len(keys)

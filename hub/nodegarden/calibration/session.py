"""
Calibration session manager.

In-memory sessions for live calibration. One session per node max.
Sessions are NOT persisted — hub restart during calibration loses
the session. Node exits via its own calibration timeout.

Stability detection: < 0.5% drift over 10 seconds (~10 samples).
"""

import logging
import math
import secrets
import time
import threading
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone

log = logging.getLogger(__name__)

# Stability parameters
STABILITY_WINDOW_SECONDS = 10
STABILITY_DRIFT_THRESHOLD = 0.005  # 0.5%
STABILITY_MIN_SAMPLES = 5
TIMEOUT_WARNING_SECONDS = 300  # 5 minutes


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class InsufficientSeparationError(ValueError):
    """The two reference points did not move the raw signal far enough apart.

    Carries the observed facts so the API can explain the failure without
    leaking division-by-zero or the internal fit.
    """

    def __init__(self, rp1, rp2):
        self.raw_1 = rp1.stable_mean
        self.raw_2 = rp2.stable_mean
        self.observed_separation = abs(rp2.stable_mean - rp1.stable_mean)
        self.required_separation = max(
            1.0, abs(rp1.stable_stddev) + abs(rp2.stable_stddev)
        )
        super().__init__(
            "The sensor signal did not change enough between the two "
            "reference points."
        )


@dataclass
class ReferencePoint:
    reference_value: float
    raw_adc: int
    stable_mean: float
    stable_stddev: float
    confirmed_at: str

    def to_dict(self) -> dict:
        return {
            "reference_value": self.reference_value,
            "raw_adc": self.raw_adc,
            "stable_mean": self.stable_mean,
            "stable_stddev": self.stable_stddev,
            "confirmed_at": self.confirmed_at,
        }


@dataclass
class StabilityState:
    is_stable: bool = False
    drift_percent: float = 0.0
    stable_since: str | None = None
    stable_mean: float = 0.0
    stable_stddev: float = 0.0

    def to_dict(self) -> dict:
        return {
            "is_stable": self.is_stable,
            "drift_percent": round(self.drift_percent, 2),
            "stable_since": self.stable_since,
        }


@dataclass
class CalibrationSession:
    session_id: str
    node_id: str
    device_id: str
    sensor_class: str
    command_id: str
    started_at: str
    generation_id: str | None = None
    status: str = "awaiting_stream"
    current_raw: int | None = None
    stability: StabilityState = field(default_factory=StabilityState)
    reference_points: list[ReferencePoint] = field(default_factory=list)
    samples_received: int = 0
    timeout_warning: bool = False
    _sample_buffer: deque = field(
        default_factory=lambda: deque(maxlen=100)
    )
    applied_version: int | None = None
    window_id: int = 0
    lock: threading.RLock = field(default_factory=threading.RLock, repr=False)
    _first_sample_at: float | None = None
    _last_stable_transition: float | None = None
    _started_at_epoch: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "device_id": self.device_id,
            "sensor_class": self.sensor_class,
            "status": self.status,
            "current_raw": self.current_raw,
            "stability": self.stability.to_dict(),
            "reference_points": [rp.to_dict() for rp in self.reference_points],
            "samples_received": self.samples_received,
            "started_at": self.started_at,
            "timeout_warning": self.timeout_warning,
        }

    def evidence(self, now: float) -> dict:
        # Only evidence for the current reference is exposed. A quiet
        # stream can lose readiness between samples, including at capture.
        with self.lock:
            samples = [(t, v) for t, v in self._sample_buffer
                       if now - STABILITY_WINDOW_SECONDS <= t <= now]
            if self.applied_version is not None:
                self._update_stability(now)
                if self.status != "awaiting_stream":
                    self.status = "stable" if self.stability.is_stable else "streaming"
            stable = (self.stability.is_stable and self.applied_version is not None
                      and len(samples) >= STABILITY_MIN_SAMPLES)
            # Expire when fewer than the required samples can remain.
            ttl = (samples[-STABILITY_MIN_SAMPLES][0] + STABILITY_WINDOW_SECONDS - now
                   if stable else 0)
            return {
                **self.to_dict(),
                "applied_version": self.applied_version,
                "signal_samples": [v for _, v in samples],
                "stable_window": self.window_id if stable else None,
                "valid_for_ms": max(0, int(ttl * 1000)),
            }

    def add_sample(self, raw: int, ts: float) -> bool:
        with self.lock:
            if self.applied_version is not None and self._sample_buffer:
                previous = self._sample_buffer[-1][0]
                if ts <= previous:
                    return False
                # A sampling gap can expire a grant before this sample
                # restores the minimum count. Never reuse that window ID.
                self._update_stability(ts)
                if ts - previous > STABILITY_WINDOW_SECONDS:
                    self._sample_buffer.clear()
                    self.stability = StabilityState()
            return self._record(raw, ts)

    def _record(self, raw: int, ts: float) -> bool:
        """Add an ADC sample and update stability.

        Returns True if stability state changed (for WS event).
        """
        if self.status == "awaiting_stream":
            self.status = "streaming"
            self._first_sample_at = ts

        self.current_raw = raw
        self.samples_received += 1
        self._sample_buffer.append((ts, raw))

        was_stable = self.stability.is_stable
        self._update_stability(ts)

        # Update session status
        if self.stability.is_stable:
            self.status = "stable"
        elif self.status == "stable":
            self.status = "streaming"

        return was_stable != self.stability.is_stable

    def _update_stability(self, now: float) -> None:
        """Calculate stability from the sample window."""
        # Get samples within the stability window
        cutoff = now - STABILITY_WINDOW_SECONDS
        window = [(t, v) for t, v in self._sample_buffer if cutoff <= t <= now]

        if len(window) < STABILITY_MIN_SAMPLES:
            self.stability.is_stable = False
            self.stability.stable_since = None
            self.stability.drift_percent = 100.0
            return

        values = [v for _, v in window]
        mean = sum(values) / len(values)

        if mean == 0:
            self.stability.is_stable = False
            self.stability.stable_since = None
            self.stability.drift_percent = 100.0
            return

        # Drift = (max - min) / mean
        drift = (max(values) - min(values)) / abs(mean)
        self.stability.drift_percent = drift * 100

        # Stddev
        variance = sum((v - mean) ** 2 for v in values) / len(values)
        stddev = math.sqrt(variance)

        newly_stable = drift < STABILITY_DRIFT_THRESHOLD

        if newly_stable and not self.stability.is_stable:
            self.window_id += 1
            self.stability.stable_since = _now_iso()
            self._last_stable_transition = now

        self.stability.is_stable = newly_stable
        self.stability.stable_mean = round(mean, 1)
        self.stability.stable_stddev = round(stddev, 1)

        if not newly_stable:
            self.stability.stable_since = None

    def preview_reference_point(self, reference_value: float) -> ReferencePoint:
        """Build the point the current stable window WOULD capture.

        Lets the API validate signal separation before mutating the session.
        """
        return ReferencePoint(
            reference_value=reference_value,
            raw_adc=int(self.stability.stable_mean),
            stable_mean=self.stability.stable_mean,
            stable_stddev=self.stability.stable_stddev,
            confirmed_at=_now_iso(),
        )

    def confirm_reference_point(
        self, reference_value: float
    ) -> ReferencePoint:
        """Capture a reference point at the current stable value."""
        rp = self.preview_reference_point(reference_value)
        self.reference_points.append(rp)
        if self.applied_version is not None:
            self._sample_buffer.clear()
            self.stability = StabilityState()
            self.current_raw = None
            self.status = "streaming"
        return rp


class SessionManager:
    """Manages in-memory calibration sessions.

    Sessions have a dedicated sample lock. Creation and conditional
    removal share a separate lock so late cleanup cannot retire a new node.
    """

    def __init__(self):
        # node_id → CalibrationSession
        self._sessions: dict[str, CalibrationSession] = {}
        self._lock = threading.Lock()

    def create(
        self,
        node_id: str,
        device_id: str,
        sensor_class: str,
        command_id: str,
        generation_id: str | None = None,
        applied_version: int | None = None,
    ) -> CalibrationSession:
        session = CalibrationSession(
            session_id=f"sess_{secrets.token_hex(8)}",
            node_id=node_id,
            device_id=device_id,
            sensor_class=sensor_class,
            command_id=command_id,
            started_at=_now_iso(),
            generation_id=generation_id,
            applied_version=applied_version,
        )
        with self._lock:
            self._sessions[node_id] = session
        log.info(
            "Calibration session %s started for %s/%s",
            session.session_id, node_id, device_id,
        )
        return session

    def get(self, node_id: str) -> CalibrationSession | None:
        return self._sessions.get(node_id)

    def get_by_session_id(
        self, node_id: str, session_id: str
    ) -> CalibrationSession | None:
        sess = self._sessions.get(node_id)
        if sess and sess.session_id == session_id:
            return sess
        return None

    def destroy(self, node_id: str, generation_id: str | None = None) -> None:
        with self._lock:
            current = self._sessions.get(node_id)
            if (current and generation_id is not None
                    and current.generation_id not in (None, generation_id)):
                return
            sess = self._sessions.pop(node_id, None)
        if sess:
            log.info(
                "Calibration session %s destroyed for %s",
                sess.session_id, node_id,
            )

    def has_active(self, node_id: str) -> bool:
        return node_id in self._sessions

    def add_sample(
        self, node_id: str, measurement_id: str, raw: int, ts: float,
        generation_id: str | None = None,
    ) -> tuple[CalibrationSession | None, bool]:
        """Feed an ADC sample into the active session.

        Called from the ingestion pipeline for calibrating payloads.
        Returns (session, stability_changed).
        """
        sess = self._sessions.get(node_id)
        if not sess:
            return None, False
        if generation_id is not None and sess.generation_id not in (
            None, generation_id
        ):
            return None, False

        # Only accept samples for the device being calibrated
        if measurement_id != sess.device_id:
            return sess, False

        changed = sess.add_sample(raw, ts)
        return sess, changed

    def mark_timeout_warnings(
        self, *, now_epoch: float, timeout_seconds: int
    ) -> list[tuple[CalibrationSession, int]]:
        """Persist the one-shot warning fact on active in-memory sessions."""
        warned = []
        for sess in list(self._sessions.values()):
            elapsed = max(0, int(now_epoch - sess._started_at_epoch))
            if (
                not sess.timeout_warning
                and not sess.stability.is_stable
                and elapsed >= timeout_seconds
            ):
                sess.timeout_warning = True
                warned.append((sess, elapsed))
        return warned

    @staticmethod
    def required_raw_separation(
        rp1: ReferencePoint, rp2: ReferencePoint
    ) -> float:
        """Minimum raw distance the two points must span to be usable.

        Derived from the evidence already on hand rather than an invented
        constant: each captured point carries the standard deviation of its own
        stable window, so the two points must be further apart than their
        combined noise. The 1.0-count floor keeps raw1 == raw2 rejected even
        when both windows were perfectly flat.
        """
        noise = abs(rp1.stable_stddev) + abs(rp2.stable_stddev)
        return max(1.0, noise)

    @staticmethod
    def raw_separation_sufficient(
        rp1: ReferencePoint, rp2: ReferencePoint
    ) -> bool:
        """Whether a slope can be derived from these two points at all."""
        separation = abs(rp2.stable_mean - rp1.stable_mean)
        return separation >= SessionManager.required_raw_separation(rp1, rp2)

    @staticmethod
    def calculate_coefficients(
        rp1: ReferencePoint, rp2: ReferencePoint
    ) -> tuple[float, float]:
        """Linear 2-point calibration.

        slope = (ref2 - ref1) / (raw2 - raw1)
        offset = ref1 - slope * raw1

        Returns (slope, offset).

        Raises InsufficientSeparationError when the sensor signal did not move
        enough between the two reference points. raw1 == raw2 would divide by
        zero; a separation smaller than the captured noise would produce a
        wildly overconfident slope from what is really the same reading twice.
        """
        if not SessionManager.raw_separation_sufficient(rp1, rp2):
            raise InsufficientSeparationError(rp1, rp2)

        raw1 = rp1.stable_mean
        raw2 = rp2.stable_mean
        ref1 = rp1.reference_value
        ref2 = rp2.reference_value

        slope = (ref2 - ref1) / (raw2 - raw1)
        offset = ref1 - slope * raw1

        return round(slope, 6), round(offset, 4)

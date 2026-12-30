"""Safe, correlated Camera snapshot ingestion.

The MQTT event names a capture; it never names a network target. This module
resolves the accepted provisioned runtime address, fetches the exact cached
frame, validates it, and makes the file visible atomically.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import socket
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.client import IncompleteRead
from pathlib import Path
from typing import Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ..db.sqlite import SQLiteManager
from ..lifecycle import current_generation
from ..ws.events import emit_snapshot_available, emit_snapshot_fetch_failed
from .network import UnsafeCameraAddress, normalize_camera_ipv4

log = logging.getLogger(__name__)

FETCH_TIMEOUT = 10.0
MAX_JPEG_BYTES = 2 * 1024 * 1024
READ_CHUNK_BYTES = 64 * 1024
RETRY_DELAYS = (0.0, 1.0, 3.0)
CAPTURE_ID_HEADER = "X-NodeGarden-Capture-Id"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class FetchFailure(Exception):
    category: str
    transient: bool = False
    detail: str = ""

    def __str__(self) -> str:
        return self.category


def _snapshot_path(
    base_dir: str,
    node_id: str,
    generation_id: str,
    capture_id: str,
    captured_at: str,
) -> str:
    """Return a collision-safe path without placing capture text in a path."""
    dt = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
    identity = hashlib.sha256(
        f"{node_id}\0{generation_id}\0{capture_id}".encode()
    ).hexdigest()[:20]
    return os.path.join(
        base_dir,
        node_id,
        dt.strftime("%Y"),
        dt.strftime("%m"),
        dt.strftime("%d"),
        f"{dt.strftime('%H%M%S')}_{identity}.jpg",
    )


def validate_jpeg(data: bytes) -> None:
    """Validate JPEG marker lengths, frame structure, scan, and final EOI."""
    if len(data) < 20 or not data.startswith(b"\xff\xd8"):
        raise FetchFailure("jpeg_invalid")

    pos = 2
    saw_dqt = False
    saw_sof = False
    saw_sos = False
    in_scan = False
    while pos < len(data):
        if not in_scan:
            if data[pos] != 0xFF:
                raise FetchFailure("jpeg_invalid")
            marker_start = pos
            while pos < len(data) and data[pos] == 0xFF:
                pos += 1
            if pos >= len(data):
                raise FetchFailure("jpeg_invalid")
            marker = data[pos]
            pos += 1
        else:
            marker_start = -1
            while pos < len(data):
                if data[pos] != 0xFF:
                    pos += 1
                    continue
                marker_start = pos
                while pos < len(data) and data[pos] == 0xFF:
                    pos += 1
                if pos >= len(data):
                    raise FetchFailure("jpeg_invalid")
                marker = data[pos]
                pos += 1
                if marker == 0x00 or 0xD0 <= marker <= 0xD7:
                    marker_start = -1
                    continue
                in_scan = False
                break
            if marker_start < 0:
                raise FetchFailure("jpeg_invalid")

        if marker == 0xD9:
            if not (saw_dqt and saw_sof and saw_sos) or pos != len(data):
                raise FetchFailure("jpeg_invalid")
            return
        if marker == 0xD8 or marker == 0x01 or 0xD0 <= marker <= 0xD7:
            if marker_start != 0:
                raise FetchFailure("jpeg_invalid")
            continue
        if marker in {0x00, 0xFF} or pos + 2 > len(data):
            raise FetchFailure("jpeg_invalid")

        segment_length = int.from_bytes(data[pos:pos + 2], "big")
        if segment_length < 2 or pos + segment_length > len(data):
            raise FetchFailure("jpeg_invalid")
        segment_end = pos + segment_length
        if marker == 0xDB:
            if segment_length < 67:
                raise FetchFailure("jpeg_invalid")
            saw_dqt = True
        elif marker in {
            0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
            0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
        }:
            if segment_length < 8:
                raise FetchFailure("jpeg_invalid")
            height = int.from_bytes(data[pos + 3:pos + 5], "big")
            width = int.from_bytes(data[pos + 5:pos + 7], "big")
            components = data[pos + 7]
            if width == 0 or height == 0 or components == 0:
                raise FetchFailure("jpeg_invalid")
            if segment_length != 8 + 3 * components:
                raise FetchFailure("jpeg_invalid")
            saw_sof = True
        elif marker == 0xDA:
            if not saw_sof or segment_length < 6:
                raise FetchFailure("jpeg_invalid")
            components = data[pos + 2]
            if components == 0 or segment_length != 6 + 2 * components:
                raise FetchFailure("jpeg_invalid")
            saw_sos = True
            in_scan = True
        pos = segment_end

    raise FetchFailure("jpeg_invalid")


class ImageFetcher:
    """Bounded per-process Camera ingestion executor."""

    def __init__(
        self,
        db: SQLiteManager,
        mqtt,
        snapshot_base_path: str,
        ws_manager=None,
        *,
        max_workers: int = 4,
        fetch_timeout: float = FETCH_TIMEOUT,
        max_bytes: int = MAX_JPEG_BYTES,
        retry_delays: tuple[float, ...] = RETRY_DELAYS,
        sleeper: Callable[[float], None] = time.sleep,
        address_validator: Callable[[object], str] = normalize_camera_ipv4,
        camera_port: int = 80,
        opener=None,
        replace: Callable[[str, str], None] = os.replace,
    ):
        if max_workers < 1:
            raise ValueError("max_workers must be positive")
        if not retry_delays:
            raise ValueError("retry_delays must contain an attempt")
        self._db = db
        self._base_path = snapshot_base_path
        self._ws = ws_manager
        self._timeout = fetch_timeout
        self._max_bytes = max_bytes
        self._retry_delays = retry_delays
        self._sleep = sleeper
        self._validate_address = address_validator
        self._camera_port = camera_port
        self._opener = opener or build_opener(_NoRedirect())
        self._replace = replace
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="camera-fetch"
        )
        # Capacity equals worker count: there is no hidden executor queue.
        self._capacity = threading.BoundedSemaphore(max_workers)
        self._admission_lock = threading.Lock()
        self._active_by_node: dict[str, str] = {}

    def shutdown(self, wait: bool = True) -> None:
        # Every admitted task owns a semaphore slot and must reach its finally
        # block; cancelling a not-yet-started Future would strand that slot.
        self._executor.shutdown(wait=wait, cancel_futures=False)

    def handle_camera_notification(self, node_id: str, payload: dict) -> bool:
        generation_id = current_generation(self._db.get_connection(), node_id)
        if generation_id is None:
            return False
        return self.handle_camera_notification_for_generation(
            node_id, payload, generation_id
        )

    def handle_camera_notification_for_generation(
        self, node_id: str, payload: dict, generation_id: str
    ) -> bool:
        """Admit one active capture per node and no queued work."""
        capture_id = payload["capture_id"]
        with self._admission_lock:
            if node_id in self._active_by_node:
                return False
            if not self._capacity.acquire(blocking=False):
                return False
            self._active_by_node[node_id] = capture_id
        try:
            future = self._executor.submit(
                self._run_admitted, node_id, payload, generation_id
            )
        except Exception:
            self._release(node_id, capture_id)
            raise
        future.add_done_callback(self._log_worker_failure)
        return True

    @staticmethod
    def _log_worker_failure(future: Future) -> None:
        error = future.exception()
        if error is not None:
            log.error("Camera ingestion worker failed: %s", type(error).__name__)

    def _run_admitted(
        self, node_id: str, payload: dict, generation_id: str
    ) -> None:
        capture_id = payload["capture_id"]
        try:
            self._fetch_and_store(node_id, payload, generation_id)
        finally:
            self._release(node_id, capture_id)

    def _release(self, node_id: str, capture_id: str) -> None:
        with self._admission_lock:
            if self._active_by_node.get(node_id) == capture_id:
                del self._active_by_node[node_id]
                self._capacity.release()

    def _fetch_and_store(
        self, node_id: str, payload: dict, generation_id: str | None = None
    ) -> str | None:
        """Synchronous qualification seam; production enters via admission."""
        conn = self._db.get_connection()
        if generation_id is None:
            generation_id = current_generation(conn, node_id)
        if generation_id is None or current_generation(conn, node_id) != generation_id:
            return None
        capture_id = payload.get("capture_id")
        resolution = payload.get("snapshot_resolution")
        trigger_type = payload.get("trigger_type", "scheduled")
        captured_at = payload.get("captured_at") or _now()
        if not isinstance(capture_id, str) or not isinstance(captured_at, str):
            return None

        snapshot_id = f"snap_{secrets.token_hex(8)}"
        inserted = conn.execute(
            """
            INSERT INTO camera_snapshots (
                snapshot_id, node_id, trigger_type, fetch_status,
                resolution, captured_at, retention_until, created_at,
                generation_id, capture_id
            ) SELECT ?, ?, ?, 'pending_fetch', ?, ?, ?, ?, ?, ?
            WHERE EXISTS (
                SELECT 1 FROM nodes WHERE node_id=? AND registration_generation=?
                    AND removed_at IS NULL
            )
            ON CONFLICT(node_id, generation_id, capture_id)
                WHERE generation_id IS NOT NULL AND capture_id IS NOT NULL
                DO NOTHING
            """,
            (
                snapshot_id, node_id, trigger_type, resolution, captured_at,
                self._retention_until(conn, captured_at), _now(),
                generation_id, capture_id, node_id, generation_id,
            ),
        ).rowcount
        if inserted != 1:
            return None

        final_path = _snapshot_path(
            self._base_path, node_id, generation_id, capture_id, captured_at
        )
        attempts = 0
        final_failure = FetchFailure("connection_failed")
        for attempt, delay in enumerate(self._retry_delays, start=1):
            attempts = attempt
            partial_path = None
            if delay:
                self._sleep(delay)
            try:
                size, digest, partial_path = self._fetch_once(
                    conn, node_id, generation_id, capture_id, final_path
                )
                if current_generation(conn, node_id) != generation_id:
                    self._unlink(partial_path)
                    self._mark_failed(
                        conn, snapshot_id, generation_id,
                        FetchFailure("registration_ended"), attempt - 1,
                    )
                    return snapshot_id
                self._replace(partial_path, final_path)
                try:
                    self._mark_stored(
                        conn, snapshot_id, generation_id, final_path,
                        size, digest, attempt - 1,
                    )
                except Exception:
                    self._unlink(final_path)
                    self._mark_failed(
                        conn, snapshot_id, generation_id,
                        FetchFailure("storage_failed"), attempt - 1,
                    )
                    self._emit_failure_if_current(
                        conn, node_id, generation_id, snapshot_id, capture_id,
                        captured_at, "storage_failed", attempt - 1,
                    )
                    return snapshot_id

                if self._ws and current_generation(conn, node_id) == generation_id:
                    emit_snapshot_available(self._ws, node_id, {
                        "snapshot_id": snapshot_id,
                        "capture_id": capture_id,
                        "node_generation": generation_id,
                        "trigger_type": trigger_type,
                        "resolution": resolution,
                        "captured_at": captured_at,
                    })
                log.info(
                    "Stored Camera capture node=%s capture=%s bytes=%d retries=%d",
                    node_id, capture_id, size, attempt - 1,
                )
                return snapshot_id
            except FetchFailure as failure:
                final_failure = failure
                log.warning(
                    "Camera fetch failed node=%s capture=%s attempt=%d "
                    "class=%s detail=%.160s",
                    node_id, capture_id, attempt, failure.category, failure.detail,
                )
                if not failure.transient or attempt == len(self._retry_delays):
                    break
            except Exception as error:
                if partial_path is not None:
                    self._unlink(partial_path)
                final_failure = FetchFailure(
                    "storage_failed", False, type(error).__name__
                )
                break

        retries = max(0, attempts - 1)
        self._mark_failed(conn, snapshot_id, generation_id, final_failure, retries)
        self._emit_failure_if_current(
            conn, node_id, generation_id, snapshot_id, capture_id,
            captured_at, final_failure.category, retries,
        )
        return snapshot_id

    def _fetch_once(
        self, conn, node_id: str, generation_id: str,
        capture_id: str, final_path: str,
    ) -> tuple[int, str, str]:
        row = conn.execute(
            "SELECT ip FROM node_runtime_state WHERE node_id=? AND generation_id=?",
            (node_id, generation_id),
        ).fetchone()
        if not row or not row["ip"]:
            raise FetchFailure("runtime_ip_unavailable")
        try:
            ip = self._validate_address(row["ip"])
        except (UnsafeCameraAddress, ValueError) as error:
            raise FetchFailure("unsafe_target", False, str(error)) from error

        authority = ip if self._camera_port == 80 else f"{ip}:{self._camera_port}"
        url = f"http://{authority}/capture?capture_id={quote(capture_id, safe='')}"
        request = Request(url, method="GET", headers={"Accept": "image/jpeg"})
        partial_path: str | None = None
        keep_partial = False
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                status = response.getcode()
                if status != 200:
                    raise FetchFailure("http_error", 500 <= status <= 599, str(status))
                mime = (response.headers.get("Content-Type") or "").split(";", 1)[0]
                if mime.strip().lower() != "image/jpeg":
                    raise FetchFailure("content_type_invalid")
                if response.headers.get(CAPTURE_ID_HEADER) != capture_id:
                    raise FetchFailure("capture_id_mismatch")
                declared = response.headers.get("Content-Length")
                declared_size = None
                if declared is not None:
                    try:
                        declared_size = int(declared)
                    except ValueError as error:
                        raise FetchFailure(
                            "http_error", False, "invalid content length"
                        ) from error
                    if declared_size < 0:
                        raise FetchFailure("http_error", False, "invalid content length")
                    if declared_size > self._max_bytes:
                        raise FetchFailure("too_large")

                Path(final_path).parent.mkdir(parents=True, exist_ok=True)
                partial_path = f"{final_path}.{secrets.token_hex(6)}.partial"
                digest = hashlib.sha256()
                size = 0
                with open(partial_path, "xb") as output:
                    while True:
                        chunk = response.read(READ_CHUNK_BYTES)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > self._max_bytes:
                            raise FetchFailure("too_large")
                        digest.update(chunk)
                        output.write(chunk)
                    output.flush()
                    os.fsync(output.fileno())

                if declared_size is not None and size != declared_size:
                    raise FetchFailure(
                        "connection_failed", True, "partial response"
                    )

                validate_jpeg(Path(partial_path).read_bytes())
                keep_partial = True
                return size, digest.hexdigest(), partial_path
        except HTTPError as error:
            raise FetchFailure(
                "http_error", 500 <= error.code <= 599, str(error.code)
            ) from error
        except (socket.timeout, TimeoutError) as error:
            raise FetchFailure("fetch_timeout", True, type(error).__name__) from error
        except IncompleteRead as error:
            raise FetchFailure("connection_failed", True, "partial response") from error
        except URLError as error:
            if isinstance(error.reason, (socket.timeout, TimeoutError)):
                raise FetchFailure("fetch_timeout", True, "url timeout") from error
            raise FetchFailure(
                "connection_failed", True, type(error.reason).__name__
            ) from error
        except (ConnectionError, BrokenPipeError) as error:
            raise FetchFailure(
                "connection_failed", True, type(error).__name__
            ) from error
        except OSError as error:
            category = "storage_failed" if partial_path else "connection_failed"
            raise FetchFailure(
                category, not bool(partial_path), type(error).__name__
            ) from error
        finally:
            if (
                not keep_partial
                and partial_path is not None
                and os.path.exists(partial_path)
            ):
                self._unlink(partial_path)

    @staticmethod
    def _retention_until(conn, captured_at: str) -> str | None:
        row = conn.execute(
            "SELECT value_json FROM hub_settings "
            "WHERE setting_key='snapshot_retention_days'"
        ).fetchone()
        try:
            days = int(json.loads(row["value_json"])) if row else 90
            captured = datetime.fromisoformat(captured_at.replace("Z", "+00:00"))
            return (captured + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (TypeError, ValueError, json.JSONDecodeError):
            return None

    @staticmethod
    def _mark_stored(
        conn, snapshot_id: str, generation_id: str, file_path: str,
        size: int, digest: str, retries: int,
    ) -> None:
        changed = conn.execute(
            """
            UPDATE camera_snapshots SET
                fetch_status='stored', file_path=?, file_size=?,
                mime_type='image/jpeg', sha256=?, stored_at=?, retry_count=?
            WHERE snapshot_id=? AND generation_id=?
              AND EXISTS (
                  SELECT 1 FROM nodes n
                  WHERE n.node_id=camera_snapshots.node_id
                    AND n.registration_generation=? AND n.removed_at IS NULL
              )
            """,
            (
                file_path, size, digest, _now(), retries,
                snapshot_id, generation_id, generation_id,
            ),
        ).rowcount
        if changed != 1:
            raise RuntimeError("snapshot finalization lost lifecycle ownership")

    @staticmethod
    def _mark_failed(
        conn, snapshot_id: str, generation_id: str,
        failure: FetchFailure, retries: int,
    ) -> None:
        conn.execute(
            """
            UPDATE camera_snapshots
            SET fetch_status='fetch_failed', last_error=?, retry_count=?
            WHERE snapshot_id=? AND generation_id=? AND fetch_status='pending_fetch'
            """,
            (failure.category, retries, snapshot_id, generation_id),
        )

    def _emit_failure_if_current(
        self, conn, node_id: str, generation_id: str, snapshot_id: str,
        capture_id: str, captured_at: str, category: str, retries: int,
    ) -> None:
        if self._ws and current_generation(conn, node_id) == generation_id:
            emit_snapshot_fetch_failed(self._ws, node_id, {
                "snapshot_id": snapshot_id,
                "capture_id": capture_id,
                "node_generation": generation_id,
                "error": category,
                "retry_count": retries,
                "captured_at": captured_at,
            })

    @staticmethod
    def _unlink(path: str) -> None:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError as error:
            log.warning(
                "Could not clean Camera ingestion file: %s", type(error).__name__
            )

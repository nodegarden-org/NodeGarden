"""Crash-honest local MP4 rendering for stored Camera snapshots.

Admission and source leases are persisted by the Camera API. This renderer
owns only execution: validate the leased source set, invoke ffmpeg without a
shell, atomically publish one verified MP4, and release every resource on every
terminal path.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import subprocess
import threading
from datetime import datetime, timezone
from pathlib import Path

from ..db.sqlite import SQLiteManager
from ..lifecycle import current_generation
from ..ws.events import emit_timelapse_ready
from .image_fetcher import FetchFailure, validate_jpeg

log = logging.getLogger(__name__)

MIN_MP4_BYTES = 32
BASE_RENDER_TIMEOUT_SECONDS = 1800
PER_FRAME_TIMEOUT_SECONDS = 5
MAX_RENDER_TIMEOUT_SECONDS = 7200


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class TimelapseFailure(RuntimeError):
    def __init__(self, code: str, detail: str = ""):
        super().__init__(code)
        self.code = code
        self.detail = detail


def _concat_quote(path: str) -> str:
    """Quote a Hub-owned path for ffmpeg's concat demuxer syntax."""
    return path.replace("'", "'\\''")


def _valid_mp4(path: str) -> bool:
    try:
        if os.path.getsize(path) < MIN_MP4_BYTES:
            return False
        with open(path, "rb") as media:
            header = media.read(16)
        return len(header) >= 12 and header[4:8] == b"ftyp"
    except OSError:
        return False


class TimelapseRenderer:
    """Run independently admitted renders, one thread per active Node."""

    def __init__(
        self,
        db: SQLiteManager,
        timelapse_base_path: str,
        ws_manager=None,
        *,
        process_factory=subprocess.Popen,
        replace=os.replace,
    ):
        self._db = db
        self._base_path = timelapse_base_path
        self._ws = ws_manager
        self._process_factory = process_factory
        self._replace = replace
        self._active: dict[str, threading.Thread] = {}
        self._active_lock = threading.Lock()

    def is_rendering(self, node_id: str) -> bool:
        # Informational only. The partial unique index is admission authority.
        with self._active_lock:
            thread = self._active.get(node_id)
            return thread is not None and thread.is_alive()

    def start_render(
        self,
        timelapse_id: str,
        node_id: str,
        start: str,
        end: str,
        generation_id: str | None = None,
    ) -> None:
        thread = threading.Thread(
            target=self._render,
            args=(timelapse_id, node_id, start, end, generation_id),
            daemon=True,
            name=f"tl-render-{node_id}",
        )
        with self._active_lock:
            # The database partial index has already admitted this job. A
            # previous thread may still be unwinding after committing its
            # terminal state; that informational bookkeeping must not reject a
            # legitimate retry after the durable lifecycle says it is allowed.
            self._active[node_id] = thread
        try:
            thread.start()
        except Exception:
            with self._active_lock:
                if self._active.get(node_id) is thread:
                    self._active.pop(node_id, None)
            raise

    def _settings(self, conn) -> tuple[int, str]:
        fps_row = conn.execute(
            "SELECT value_json FROM hub_settings WHERE setting_key='timelapse_fps'"
        ).fetchone()
        res_row = conn.execute(
            "SELECT value_json FROM hub_settings "
            "WHERE setting_key='timelapse_resolution'"
        ).fetchone()
        try:
            fps = int(json.loads(fps_row["value_json"])) if fps_row else 24
        except (TypeError, ValueError, json.JSONDecodeError):
            fps = 24
        if not 1 <= fps <= 60:
            fps = 24
        try:
            resolution = str(json.loads(res_row["value_json"])) if res_row else "1280x720"
        except (TypeError, ValueError, json.JSONDecodeError):
            resolution = "1280x720"
        if resolution not in {"640x480", "1280x720", "1920x1080"}:
            resolution = "1280x720"
        return fps, resolution

    @staticmethod
    def _leased_sources(conn, timelapse_id: str):
        return conn.execute(
            """
            SELECT s.snapshot_id, s.file_path, s.file_size, s.mime_type,
                   s.fetch_status, s.captured_at
            FROM timelapse_snapshot_leases l
            JOIN camera_snapshots s ON s.snapshot_id=l.snapshot_id
            WHERE l.timelapse_id=?
            ORDER BY l.ordinal ASC
            """,
            (timelapse_id,),
        ).fetchall()

    @staticmethod
    def _validate_sources(rows) -> None:
        if len(rows) < 2:
            raise TimelapseFailure("not_enough_frames")
        for row in rows:
            path = row["file_path"]
            if row["fetch_status"] != "stored" or not path or not os.path.isfile(path):
                raise TimelapseFailure("source_missing", row["snapshot_id"])
            if row["mime_type"] != "image/jpeg" or not row["file_size"]:
                raise TimelapseFailure("source_invalid", row["snapshot_id"])
            try:
                validate_jpeg(Path(path).read_bytes())
            except (OSError, FetchFailure):
                raise TimelapseFailure("source_invalid", row["snapshot_id"])

    def _run_ffmpeg(
        self, rows, fps: int, resolution: str, concat_path: str, output_path: str
    ) -> None:
        with open(concat_path, "x", encoding="utf-8") as source_list:
            for row in rows:
                source_list.write(f"file '{_concat_quote(row['file_path'])}'\n")
                source_list.write(f"duration {1.0 / fps:.9f}\n")
            source_list.write(f"file '{_concat_quote(rows[-1]['file_path'])}'\n")
            source_list.flush()
            os.fsync(source_list.fileno())

        argv = [
            "ffmpeg", "-nostdin", "-y", "-f", "concat", "-safe", "0",
            "-i", concat_path, "-vf", f"scale={resolution.replace('x', ':')}",
            "-c:v", "libx264", "-preset", "medium", "-crf", "23",
            "-pix_fmt", "yuv420p", "-r", str(fps), "-f", "mp4", output_path,
        ]
        timeout = min(
            MAX_RENDER_TIMEOUT_SECONDS,
            max(BASE_RENDER_TIMEOUT_SECONDS, len(rows) * PER_FRAME_TIMEOUT_SECONDS),
        )
        process = None
        try:
            process = self._process_factory(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            _, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as error:
            if process is not None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
            raise TimelapseFailure("ffmpeg_failed", "timeout") from error
        except (OSError, subprocess.SubprocessError) as error:
            raise TimelapseFailure("ffmpeg_failed", type(error).__name__) from error
        if process.returncode != 0:
            detail = (stderr or b"")[-500:]
            if isinstance(detail, bytes):
                detail = detail.decode("utf-8", "replace")
            raise TimelapseFailure("ffmpeg_failed", detail)

    def _render(
        self,
        timelapse_id: str,
        node_id: str,
        start: str,
        end: str,
        generation_id: str | None,
    ) -> None:
        del start, end  # Persisted leases, not mutable request text, are authority.
        conn = self._db.get_connection()
        final_path = None
        temp_path = None
        concat_path = None
        completed = False
        try:
            if generation_id is None:
                job = conn.execute(
                    "SELECT generation_id FROM timelapse_assets WHERE timelapse_id=?",
                    (timelapse_id,),
                ).fetchone()
                generation_id = job["generation_id"] if job else None
            changed = conn.execute(
                """
                UPDATE timelapse_assets
                SET render_status='rendering', failure_code=NULL, updated_at=?
                WHERE timelapse_id=? AND node_id=? AND generation_id=?
                  AND render_status='pending'
                  AND EXISTS (
                      SELECT 1 FROM nodes n WHERE n.node_id=?
                        AND n.registration_generation=? AND n.removed_at IS NULL
                  )
                """,
                (_now(), timelapse_id, node_id, generation_id, node_id, generation_id),
            ).rowcount
            if changed != 1:
                raise TimelapseFailure("storage_failed", "admission ownership lost")

            rows = self._leased_sources(conn, timelapse_id)
            self._validate_sources(rows)
            fps, resolution = self._settings(conn)

            output_dir = os.path.join(self._base_path, node_id)
            Path(output_dir).mkdir(parents=True, exist_ok=True)
            token = secrets.token_hex(6)
            final_path = os.path.join(output_dir, f"{timelapse_id}.mp4")
            temp_path = os.path.join(output_dir, f"{timelapse_id}.{token}.mp4.tmp")
            concat_path = os.path.join(output_dir, f"{timelapse_id}.{token}.concat.tmp")

            self._run_ffmpeg(rows, fps, resolution, concat_path, temp_path)
            if not _valid_mp4(temp_path):
                raise TimelapseFailure("ffmpeg_failed", "invalid mp4 output")
            with open(temp_path, "rb") as rendered:
                os.fsync(rendered.fileno())
            self._replace(temp_path, final_path)
            temp_path = None
            file_size = os.path.getsize(final_path)

            try:
                with self._db.transaction() as tx:
                    finalized = tx.execute(
                        """
                        UPDATE timelapse_assets SET render_status='completed',
                            file_path=?, file_size=?, failure_code=NULL,
                            snapshot_count=?, updated_at=?
                        WHERE timelapse_id=? AND node_id=? AND generation_id=?
                          AND render_status='rendering'
                          AND EXISTS (
                              SELECT 1 FROM nodes n WHERE n.node_id=?
                                AND n.registration_generation=?
                                AND n.removed_at IS NULL
                          )
                        """,
                        (
                            final_path, file_size, len(rows), _now(), timelapse_id,
                            node_id, generation_id, node_id, generation_id,
                        ),
                    ).rowcount
                    if finalized != 1:
                        raise TimelapseFailure("storage_failed", "finalization lost")
                    tx.execute(
                        "DELETE FROM timelapse_snapshot_leases WHERE timelapse_id=?",
                        (timelapse_id,),
                    )
            except Exception:
                self._unlink(final_path)
                final_path = None
                raise
            completed = True
            log.info(
                "Timelapse %s rendered: %d frames, %d bytes",
                timelapse_id, len(rows), file_size,
            )
            if self._ws and current_generation(conn, node_id) == generation_id:
                emit_timelapse_ready(self._ws, node_id, {
                    "timelapse_id": timelapse_id,
                    "render_status": "completed",
                    "file_size": file_size,
                })
        except TimelapseFailure as failure:
            self._fail_job(conn, timelapse_id, node_id, generation_id, failure)
        except Exception as error:
            log.exception("Timelapse render failed for %s", timelapse_id)
            self._fail_job(
                conn, timelapse_id, node_id, generation_id,
                TimelapseFailure("storage_failed", type(error).__name__),
            )
        finally:
            if not completed and final_path:
                self._unlink(final_path)
            if temp_path:
                self._unlink(temp_path)
            if concat_path:
                self._unlink(concat_path)
            with self._active_lock:
                current = self._active.get(node_id)
                if current is threading.current_thread():
                    self._active.pop(node_id, None)

    def _fail_job(
        self, conn, timelapse_id: str, node_id: str,
        generation_id: str | None, failure: TimelapseFailure,
    ) -> None:
        log.error(
            "Timelapse %s failed: %s %.500s",
            timelapse_id, failure.code, failure.detail,
        )
        try:
            with self._db.transaction() as tx:
                tx.execute(
                    """
                    UPDATE timelapse_assets SET render_status='failed',
                        failure_code=?, file_path=NULL, file_size=NULL, updated_at=?
                    WHERE timelapse_id=? AND render_status IN ('pending','rendering')
                    """,
                    (failure.code, _now(), timelapse_id),
                )
                tx.execute(
                    "DELETE FROM timelapse_snapshot_leases WHERE timelapse_id=?",
                    (timelapse_id,),
                )
        except Exception:
            log.exception("Could not persist failed Timelapse %s", timelapse_id)
        if self._ws and current_generation(conn, node_id) == generation_id:
            emit_timelapse_ready(self._ws, node_id, {
                "timelapse_id": timelapse_id,
                "render_status": "failed",
                "failure_code": failure.code,
            })

    @staticmethod
    def _unlink(path: str) -> None:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        except OSError as error:
            log.warning("Could not clean Timelapse file: %s", type(error).__name__)

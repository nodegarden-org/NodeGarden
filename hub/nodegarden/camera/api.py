"""
Camera & Media — /api/nodes/{node_id}/camera

Snapshots, timelapse, legacy MJPEG stream proxy, storage summary.

Camera media belongs to the LOGICAL node, not to the generation that
captured it. Historical reads therefore span the node's reinstall lineage: a
node that was reflashed and recovered keeps the pictures it took before the
repair, because the plant, the pot and the person did not change. They stop
at a reassociation boundary, where the board became a different logical node.

Operational paths are the opposite and stay that way: ingestion, capture
correlation, manual capture, live view and render finalization are pinned to
the exact current generation, which is what makes a stale pre-reinstall event
fail closed. Reads are widened here; writes are not.
"""

from ..node_detail.registration import require_registration

import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel

from ..api.deps import get_db
from ..commands.service import command_to_dict, create_command
from ..db.sqlite import SQLiteManager
from ..lifecycle import lineage_sql_filter
from ..node_detail.service import build_node_snapshot
from .ownership import pending_generations, serialized_media
from .stream import (
    CAMERA_NOT_READY,
    CameraStreamError,
    CameraStreamProxy,
    NODE_UNREACHABLE,
    STREAM_CONTENT_TYPE,
    STREAM_ERROR_MESSAGE,
    STREAM_ERROR_STATUS,
    STREAM_IN_USE,
    LiveTargetPolicy,
    StreamLeaseRegistry,
)
from .timelapse import TimelapseRenderer

router = APIRouter(
    prefix="/api/nodes/{node_id}/camera", tags=["camera"]
)

#: The Hub's live-view leases.  One per Node, process-wide, lock-protected —
#: see ``stream.StreamLeaseRegistry`` for why it is per Node and not global.
STREAM_LEASES = StreamLeaseRegistry()

#: How a persisted runtime address becomes a live-view destination.  Shipping
#: configuration: fixed port 80 and the strict private-IPv4 policy.
STREAM_TARGET_POLICY = LiveTargetPolicy()


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _require_node(conn, node_id: str):
    """Validate that the current registration exists."""
    row = conn.execute(
        "SELECT node_id, registration_generation FROM nodes "
        "WHERE node_id = ? AND removed_at IS NULL",
        (node_id,),
    ).fetchone()
    if not row:
        raise HTTPException(404)
    return row


def _media_lineage(conn, node) -> tuple[str, list]:
    """Which generations' media this logical node owns.

    One place, so a surface cannot drift: everything a person can list, open,
    delete, count or build a timelapse from asks the same question.
    """
    clause, lineage = lineage_sql_filter(conn, node)
    if pending_generations(conn).intersection(lineage):
        raise HTTPException(409, detail={
            "error": "media_busy", "message": "Camera media removal is in progress.",
        })
    return clause, lineage


def _get_renderer(request: Request) -> TimelapseRenderer:
    return request.app.state.timelapse_renderer


# ── Snapshots ──────────────────────────────────────────────────

@router.get("/snapshots")
def list_snapshots(
    node_id: str,
    start: str | None = Query(None),
    end: str | None = Query(None),
    fetch_status: str | None = Query(None),
    trigger_type: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    before_captured_at: str | None = Query(None),
    before_snapshot_id: str | None = Query(None),
    registration_id: str | None = None,
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)

    lineage_clause, lineage_params = _media_lineage(conn, node)
    where = ["node_id = ?", lineage_clause]
    params: list = [node_id, *lineage_params]

    if registration_id is not None:
        require_registration(node, registration_id)
        where.append("generation_id = ?")
        params.append(node["registration_generation"])
    if start:
        where.append("captured_at >= ?")
        params.append(start)
    if end:
        where.append("captured_at <= ?")
        params.append(end)
    if fetch_status:
        where.append("fetch_status = ?")
        params.append(fetch_status)
    if trigger_type:
        where.append("trigger_type = ?")
        params.append(trigger_type)
    if before_captured_at and before_snapshot_id:
        where.append(
            "(captured_at < ? OR "
            "(captured_at = ? AND snapshot_id < ?))"
        )
        params.extend([before_captured_at, before_captured_at, before_snapshot_id])

    rows = conn.execute(
        f"""
        SELECT * FROM camera_snapshots
        WHERE {' AND '.join(where)}
        ORDER BY captured_at DESC, snapshot_id DESC
        LIMIT ?
        """,
        params + [limit + 1],
    ).fetchall()

    has_more = len(rows) > limit
    current = node["registration_generation"]
    items = [
        {
            "snapshot_id": r["snapshot_id"],
            "capture_id": r["capture_id"],
            "trigger_type": r["trigger_type"],
            "fetch_status": r["fetch_status"],
            "resolution": r["resolution"],
            "file_size": r["file_size"],
            "mime_type": r["mime_type"],
            "last_error": r["last_error"],
            "retry_count": r["retry_count"],
            "captured_at": r["captured_at"],
            "stored_at": r["stored_at"],
            "retention_until": r["retention_until"],
            # Provenance a person can act on, without leaking a generation id:
            # this frame was taken by the same logical node, before its last
            # repair. The UI qualifies it; it never implies current health.
            "before_last_reinstall": r["generation_id"] != current,
        }
        for r in rows[:limit]
    ]

    result = {"items": items, "has_more": has_more}
    if has_more and items:
        last = items[-1]
        result["next_cursor"] = {
            "before_captured_at": last["captured_at"],
            "before_snapshot_id": last["snapshot_id"],
        }
    return result


@router.post("/snapshots", status_code=202)
def request_manual_snapshot(
    node_id: str,
    db: SQLiteManager = Depends(get_db),
):
    """Create one current-generation manual capture command.

    HTTP acceptance means only that the durable command exists. A successful
    command Ack means the firmware captured a frame; only the later
    ``snapshot_available`` event plus the REST snapshot resource means the Hub
    validated and stored it.
    """
    with db.transaction() as conn:
        node = conn.execute(
            "SELECT node_id, provisioning_state, registration_generation "
            "FROM nodes WHERE node_id=? AND removed_at IS NULL",
            (node_id,),
        ).fetchone()
        if not node:
            raise HTTPException(404, detail={
                "error": "node_not_found", "message": "Node not found."
            })
        if node["provisioning_state"] != "provisioned":
            raise HTTPException(409, detail={
                "error": "camera_not_ready",
                "message": "This Camera has not finished setup yet.",
            })

        snapshot = build_node_snapshot(conn, node_id)
        if snapshot.camera_capable is not True or snapshot.camera_configured is not True:
            raise HTTPException(409, detail={
                "error": "camera_not_ready",
                "message": "This node has no configured Camera.",
            })
        if snapshot.camera_state != "ready":
            raise HTTPException(409, detail={
                "error": "camera_not_ready",
                "message": "The configured Camera is not currently ready.",
            })
        if snapshot.connectivity_status != "online":
            raise HTTPException(409, detail={
                "error": "node_unreachable",
                "message": "The Camera node is not currently reachable.",
            })
        if STREAM_LEASES.held(node_id):
            raise HTTPException(409, detail={
                "error": "camera_busy",
                "message": "Stop the live view before taking a snapshot.",
            })

        try:
            row = create_command(conn, node_id, "camera_capture")
        except sqlite3.IntegrityError as error:
            active = conn.execute(
                "SELECT * FROM node_commands WHERE node_id=? "
                "AND generation_id=? AND cmd_type='camera_capture' "
                "AND delivery_status IN ('pending','sent') LIMIT 1",
                (node_id, node["registration_generation"]),
            ).fetchone()
            if active:
                raise HTTPException(409, detail={
                    "error": "camera_busy",
                    "message": "A snapshot request is already in progress.",
                    "command_id": active["command_id"],
                }) from error
            raise

    return command_to_dict(db.get_connection(), row)


@router.get("/snapshots/{snapshot_id}")
def get_snapshot(
    node_id: str,
    snapshot_id: str,
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)
    lineage_clause, lineage_params = _media_lineage(conn, node)
    row = conn.execute(
        f"SELECT * FROM camera_snapshots "
        f"WHERE snapshot_id = ? AND node_id = ? AND {lineage_clause}",
        [snapshot_id, node_id, *lineage_params],
    ).fetchone()
    if not row:
        raise HTTPException(404)
    return {
        "snapshot_id": row["snapshot_id"],
        "capture_id": row["capture_id"],
        "trigger_type": row["trigger_type"],
        "fetch_status": row["fetch_status"],
        "resolution": row["resolution"],
        "file_size": row["file_size"],
        "mime_type": row["mime_type"],
        "sha256": row["sha256"],
        "file_path": row["file_path"],
        "last_error": row["last_error"],
        "retry_count": row["retry_count"],
        "captured_at": row["captured_at"],
        "stored_at": row["stored_at"],
        "retention_until": row["retention_until"],
        "before_last_reinstall": (
            row["generation_id"] != node["registration_generation"]
        ),
    }


@router.get("/snapshots/{snapshot_id}/image")
def get_snapshot_image(
    node_id: str,
    snapshot_id: str,
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)
    lineage_clause, lineage_params = _media_lineage(conn, node)
    row = conn.execute(
        f"SELECT fetch_status, file_path, sha256 FROM camera_snapshots "
        f"WHERE snapshot_id = ? AND node_id = ? AND {lineage_clause}",
        [snapshot_id, node_id, *lineage_params],
    ).fetchone()
    if not row:
        raise HTTPException(404)

    status = row["fetch_status"]
    if status != "stored":
        messages = {
            "pending_fetch": "Image not yet fetched from node",
            "fetch_failed": "Image fetch failed",
            "pruned": "Image pruned by retention policy",
        }
        raise HTTPException(404, detail=messages.get(status, "Not available"))

    if not row["file_path"] or not os.path.exists(row["file_path"]):
        raise HTTPException(404, detail="Image file not found on disk")

    return FileResponse(
        row["file_path"],
        media_type="image/jpeg",
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "ETag": f'"{row["sha256"]}"' if row["sha256"] else None,
        },
    )


@router.delete("/snapshots/{snapshot_id}", status_code=204)
@serialized_media()
def delete_snapshot(
    node_id: str,
    snapshot_id: str,
    db: SQLiteManager = Depends(get_db),
):
    with db.transaction() as conn:
        node = _require_node(conn, node_id)
        lineage_clause, lineage_params = _media_lineage(conn, node)
        row = conn.execute(
            f"SELECT file_path, fetch_status FROM camera_snapshots "
            f"WHERE snapshot_id = ? AND node_id = ? AND {lineage_clause}",
            [snapshot_id, node_id, *lineage_params],
        ).fetchone()
        if not row:
            raise HTTPException(404)
        leased = conn.execute(
            "SELECT 1 FROM timelapse_snapshot_leases WHERE snapshot_id=? LIMIT 1",
            (snapshot_id,),
        ).fetchone()
        if leased:
            raise HTTPException(409, detail={
                "error": "snapshot_in_use",
                "message": "This snapshot is being used by an active timelapse.",
            })
        conn.execute(
            "UPDATE camera_snapshots SET fetch_status='pruned' WHERE snapshot_id=?",
            (snapshot_id,),
        )
    if row["fetch_status"] == "stored" and row["file_path"]:
        try:
            os.unlink(row["file_path"])
        except FileNotFoundError:
            pass
        except OSError as error:
            # The file still occupies storage, so restore the authoritative
            # row instead of claiming it was pruned. No renderer could lease it
            # during the brief pruned state.
            with db.transaction() as conn:
                conn.execute(
                    "UPDATE camera_snapshots SET fetch_status='stored' "
                    "WHERE snapshot_id=? AND fetch_status='pruned'",
                    (snapshot_id,),
                )
            raise HTTPException(500, detail={
                "error": "storage_failed",
                "message": "The snapshot could not be removed from storage.",
            }) from error


# ── Live Stream ────────────────────────────────────────────────

def _live_gate(conn, node_id: str):
    """Everything that must be true before a live view may be attempted.

    A conjunction, evaluated in the order a person would ask it: does this node
    exist, was a camera configured for it, did that camera actually come up,
    and can we reach it.  Legacy ``nodes.has_camera`` is deliberately absent —
    it is derived from a field the firmware never publishes, so it reads false
    for a working ESP32-CAM and is not operational authority for anything.
    """
    snapshot = build_node_snapshot(conn, node_id)

    # Design capability: this board cannot host a camera at all.
    if snapshot.camera_capable is not True:
        raise HTTPException(404, detail="Node is not Camera-capable")
    # Intent: the applied config carries no camera.
    if snapshot.camera_configured is not True:
        raise CameraStreamError(CAMERA_NOT_READY, "camera is not configured")
    # Runtime truth: the only fact that may enable a live view.
    if snapshot.camera_state != "ready":
        raise CameraStreamError(CAMERA_NOT_READY, f"camera is {snapshot.camera_state}")
    if snapshot.connectivity_status != "online":
        raise CameraStreamError(NODE_UNREACHABLE, "node is not online")
    return STREAM_TARGET_POLICY.target_for(snapshot.ip)


def _stream_error_response(error: CameraStreamError) -> HTTPException:
    """A stable status and calm copy — never a raw socket message."""
    return HTTPException(
        STREAM_ERROR_STATUS.get(error.category, 502),
        detail={
            "error": error.category,
            "message": STREAM_ERROR_MESSAGE.get(
                error.category, "The live view is unavailable."
            ),
        },
    )


async def _relay_to_browser(request: Request, proxy: CameraStreamProxy):
    """Relay upstream bytes to the browser, and STOP when the browser leaves.

    The disconnect is polled here rather than left to the framework, because
    the framework does not do it.  Starlette 1.3's StreamingResponse has no
    disconnect listener on the ASGI 2.4+ path — it awaits the body iterator and
    relies on ``send()`` raising OSError — and Uvicorn does not raise there, it
    discards writes for a connection that is already gone.

    Measured, not assumed: without this poll a browser closing its tab left the
    Hub reading the node to the end of the stream and never released the lease,
    so the node stayed unwatchable and its camera stayed held. Now the loop
    returns on the next iteration, the ``finally`` closes the node connection,
    and the node is free to take its camera back.
    """
    try:
        while True:
            if await request.is_disconnected():
                return
            # The upstream read blocks; keeping it off the event loop is what
            # lets the disconnect check above actually get a turn.
            chunk = await run_in_threadpool(proxy.read_chunk)
            if not chunk:
                return
            yield chunk
    except CameraStreamError:
        # Headers are long gone, so there is no status left to send. Ending the
        # response is the honest answer; the reason is logged, not invented for
        # the browser.
        return
    finally:
        proxy.close()


@router.get("/live")
def live_availability(
    node_id: str,
    db: SQLiteManager = Depends(get_db),
):
    """Can a live view be opened right now, and if not, why?

    Answered WITHOUT taking the lease and WITHOUT contacting the node, so
    asking the question never costs the thing being asked about.

    This exists because an ``<img>`` reports failure as a single untyped error
    event. Without it the UI can only ever say "the live view failed", which
    turns "someone else is watching" — a calm, self-resolving state with an
    obvious retry — into what looks like a broken camera.
    """
    conn = db.get_connection()
    try:
        _live_gate(conn, node_id)
    except CameraStreamError as error:
        return {
            "available": False,
            "reason": error.category,
            "message": STREAM_ERROR_MESSAGE.get(
                error.category, "The live view is unavailable."
            ),
        }
    if STREAM_LEASES.held(node_id):
        return {
            "available": False,
            "reason": STREAM_IN_USE,
            "message": STREAM_ERROR_MESSAGE[STREAM_IN_USE],
        }
    return {"available": True, "reason": None, "message": None}


@router.get("/stream")
def stream_proxy(
    request: Request,
    node_id: str,
    db: SQLiteManager = Depends(get_db),
):
    """Relay one live MJPEG view from the node to the browser.

    The response only becomes a 200 once the upstream has proved it is really a
    live view.  Everything before that point — a camera that is not ready, a
    viewer that already holds the node, a portal page where a stream should be
    — fails with a status the browser can act on instead of a broken image.
    """
    conn = db.get_connection()
    try:
        target = _live_gate(conn, node_id)
        proxy = CameraStreamProxy(node_id, target, STREAM_LEASES)
        # Opening validates status, content type and boundary. It is done HERE,
        # before the StreamingResponse exists, because after the first byte
        # there is no status code left to be honest with.
        proxy.open()
    except CameraStreamError as error:
        raise _stream_error_response(error) from error

    return StreamingResponse(
        _relay_to_browser(request, proxy),
        media_type=STREAM_CONTENT_TYPE,
        headers={"Cache-Control": "no-store"},
    )


# ── Timelapse ──────────────────────────────────────────────────

class TimelapseRequest(BaseModel):
    start: datetime
    end: datetime


def _utc_range_value(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise HTTPException(422, detail={
            "error": "invalid_range",
            "message": "Timelapse dates must include a timezone.",
        })
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@router.get("/timelapse")
def list_timelapses(
    node_id: str,
    render_status: str | None = Query(None),
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)

    lineage_clause, lineage_params = _media_lineage(conn, node)
    where = ["node_id = ?", lineage_clause]
    params: list = [node_id, *lineage_params]
    if render_status:
        where.append("render_status = ?")
        params.append(render_status)

    rows = conn.execute(
        f"""
        SELECT * FROM timelapse_assets
        WHERE {' AND '.join(where)}
        ORDER BY created_at DESC
        """,
        params,
    ).fetchall()

    return {
        "items": [
            {
                "timelapse_id": r["timelapse_id"],
                "time_range_start": r["time_range_start"],
                "time_range_end": r["time_range_end"],
                "render_status": r["render_status"],
                "file_size": r["file_size"],
                "snapshot_count": r["snapshot_count"],
                "failure_code": r["failure_code"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]
    }


@router.get("/timelapse/{timelapse_id}")
def get_timelapse(
    node_id: str,
    timelapse_id: str,
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)
    lineage_clause, lineage_params = _media_lineage(conn, node)
    row = conn.execute(
        f"SELECT * FROM timelapse_assets "
        f"WHERE timelapse_id = ? AND node_id = ? AND {lineage_clause}",
        [timelapse_id, node_id, *lineage_params],
    ).fetchone()
    if not row:
        raise HTTPException(404)

    return {
        "timelapse_id": row["timelapse_id"],
        "time_range_start": row["time_range_start"],
        "time_range_end": row["time_range_end"],
        "render_status": row["render_status"],
        "file_path": row["file_path"],
        "file_size": row["file_size"],
        "snapshot_count": row["snapshot_count"],
        "failure_code": row["failure_code"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


@router.get("/timelapse/{timelapse_id}/video")
@serialized_media()
def get_timelapse_video(
    node_id: str,
    timelapse_id: str,
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)
    lineage_clause, lineage_params = _media_lineage(conn, node)
    row = conn.execute(
        f"SELECT render_status, file_path FROM timelapse_assets "
        f"WHERE timelapse_id = ? AND node_id = ? AND {lineage_clause}",
        [timelapse_id, node_id, *lineage_params],
    ).fetchone()
    if not row:
        raise HTTPException(404)
    if row["render_status"] != "completed":
        messages = {
            "pending": "Timelapse is queued for rendering",
            "rendering": "Timelapse is still rendering",
            "failed": "Timelapse render failed",
        }
        raise HTTPException(
            404, detail=messages.get(row["render_status"], "Not available")
        )

    if not row["file_path"] or not os.path.exists(row["file_path"]):
        conn.execute(
            "UPDATE timelapse_assets SET render_status='failed', "
            "failure_code='storage_failed', file_path=NULL, file_size=NULL, "
            "updated_at=? WHERE timelapse_id=? AND render_status='completed'",
            (_now(), timelapse_id),
        )
        raise HTTPException(404, detail="Video file not found on disk")

    return FileResponse(row["file_path"], media_type="video/mp4")


@router.post("/timelapse", status_code=202)
@serialized_media()
def create_timelapse(
    node_id: str,
    body: TimelapseRequest,
    db: SQLiteManager = Depends(get_db),
    renderer: TimelapseRenderer = Depends(_get_renderer),
):
    start = _utc_range_value(body.start)
    end = _utc_range_value(body.end)
    if body.start >= body.end:
        raise HTTPException(422, detail={
            "error": "invalid_range", "message": "Start must be before end."
        })
    tl_id = f"tl_{secrets.token_hex(8)}"
    now = _now()
    try:
        with db.transaction() as conn:
            node = _require_node(conn, node_id)
            # A grow does not restart because a node was repaired. Frames from
            # every generation in this logical node's reinstall lineage are
            # admissible, ordered by capture time, so a reinstall halfway
            # through a season does not silently truncate the clip. The render
            # itself still belongs to the CURRENT generation below.
            lineage_clause, lineage_params = _media_lineage(conn, node)
            sources = conn.execute(
                f"""
                SELECT snapshot_id FROM camera_snapshots
                WHERE node_id=? AND {lineage_clause} AND fetch_status='stored'
                  AND file_path IS NOT NULL AND file_size > 0
                  AND mime_type='image/jpeg'
                  AND captured_at >= ? AND captured_at <= ?
                ORDER BY captured_at ASC, snapshot_id ASC
                """,
                [node_id, *lineage_params, start, end],
            ).fetchall()
            if len(sources) < 2:
                raise HTTPException(409, detail={
                    "error": "not_enough_frames",
                    "message": "At least two stored snapshots are needed.",
                })
            conn.execute(
                """
                INSERT INTO timelapse_assets (
                    timelapse_id, node_id, time_range_start, time_range_end,
                    render_status, snapshot_count, created_at, updated_at,
                    generation_id
                ) VALUES (?, ?, ?, ?, 'pending', ?, ?, ?, ?)
                """,
                (
                    tl_id, node_id, start, end, len(sources), now, now,
                    node["registration_generation"],
                ),
            )
            conn.executemany(
                "INSERT INTO timelapse_snapshot_leases "
                "(timelapse_id,snapshot_id,ordinal) VALUES (?,?,?)",
                [(tl_id, row["snapshot_id"], index) for index, row in enumerate(sources)],
            )
            generation_id = node["registration_generation"]
    except sqlite3.IntegrityError as error:
        raise HTTPException(409, detail={
            "error": "timelapse_busy",
            "message": "A timelapse is already being created for this Camera.",
        }) from error

    try:
        renderer.start_render(tl_id, node_id, start, end, generation_id)
    except Exception as error:
        with db.transaction() as conn:
            conn.execute(
                "UPDATE timelapse_assets SET render_status='failed', "
                "failure_code='storage_failed', updated_at=? WHERE timelapse_id=?",
                (_now(), tl_id),
            )
            conn.execute(
                "DELETE FROM timelapse_snapshot_leases WHERE timelapse_id=?",
                (tl_id,),
            )
        raise HTTPException(503, detail={
            "error": "storage_failed",
            "message": "The timelapse could not be started.",
        }) from error

    return {
        "timelapse_id": tl_id,
        "time_range_start": start,
        "time_range_end": end,
        "render_status": "pending",
        "snapshot_count": len(sources),
        "failure_code": None,
        "created_at": now,
    }


@router.delete("/timelapse/{timelapse_id}", status_code=204)
@serialized_media()
def delete_timelapse(
    node_id: str,
    timelapse_id: str,
    db: SQLiteManager = Depends(get_db),
    renderer: TimelapseRenderer = Depends(_get_renderer),
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)
    lineage_clause, lineage_params = _media_lineage(conn, node)
    row = conn.execute(
        f"SELECT * FROM timelapse_assets "
        f"WHERE timelapse_id = ? AND node_id = ? AND {lineage_clause}",
        [timelapse_id, node_id, *lineage_params],
    ).fetchone()
    if not row:
        raise HTTPException(404)
    if row["render_status"] in ("pending", "rendering"):
        raise HTTPException(
            409, detail="Cannot delete while rendering"
        )

    if row["file_path"]:
        try:
            os.unlink(row["file_path"])
        except FileNotFoundError:
            pass
        except OSError as error:
            raise HTTPException(500, detail={
                "error": "storage_failed",
                "message": "The timelapse could not be removed from storage.",
            }) from error

    conn.execute(
        "DELETE FROM timelapse_assets WHERE timelapse_id = ?",
        (timelapse_id,),
    )


# ── Storage ────────────────────────────────────────────────────

@router.get("/storage")
def get_storage_summary(
    node_id: str,
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)
    # Membership must equal what this node's Camera surface can actually open,
    # or the number is a different question's answer. Same lineage, same rows.
    lineage_clause, lineage_params = _media_lineage(conn, node)

    snap = conn.execute(
        f"""
        SELECT
            COUNT(*) AS cnt,
            COALESCE(SUM(file_size), 0) AS total_bytes,
            MIN(captured_at) AS oldest,
            MAX(captured_at) AS newest
        FROM camera_snapshots
        WHERE node_id = ? AND fetch_status = 'stored' AND {lineage_clause}
        """,
        [node_id, *lineage_params],
    ).fetchone()

    tl = conn.execute(
        f"""
        SELECT
            COUNT(*) AS cnt,
            COALESCE(SUM(file_size), 0) AS total_bytes
        FROM timelapse_assets
        WHERE node_id = ? AND render_status = 'completed' AND {lineage_clause}
        """,
        [node_id, *lineage_params],
    ).fetchone()

    ret_row = conn.execute(
        "SELECT value_json FROM hub_settings "
        "WHERE setting_key = 'snapshot_retention_days'"
    ).fetchone()
    retention_days = json.loads(ret_row["value_json"]) if ret_row else 90

    # Estimate daily bytes from recent data
    estimated_daily = 0
    if snap["cnt"] > 0 and snap["oldest"] and snap["newest"]:
        try:
            oldest = datetime.fromisoformat(snap["oldest"].replace("Z", "+00:00"))
            newest = datetime.fromisoformat(snap["newest"].replace("Z", "+00:00"))
            days = max((newest - oldest).total_seconds() / 86400, 1)
            estimated_daily = int(snap["total_bytes"] / days)
        except Exception:
            pass

    snap_bytes = snap["total_bytes"]
    tl_bytes = tl["total_bytes"]

    return {
        "snapshot_count": snap["cnt"],
        "snapshot_storage_bytes": snap_bytes,
        "oldest_snapshot": snap["oldest"],
        "newest_snapshot": snap["newest"],
        "timelapse_count": tl["cnt"],
        "timelapse_storage_bytes": tl_bytes,
        "total_storage_bytes": snap_bytes + tl_bytes,
        "retention_days": retention_days,
        "estimated_daily_bytes": estimated_daily,
    }

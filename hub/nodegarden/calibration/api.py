"""
Calibration — /api/nodes/{node_id}/calibration

Session-based calibration for pH and EC probes.
Active sessions live in memory. Results persist in SQLite.
"""

import json
import secrets
import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, FiniteFloat

from ..api.deps import get_db
from ..db.sqlite import SQLiteManager
from ..commands.service import create_command
from .session import InsufficientSeparationError, SessionManager
from .procedure import ProcedureRequest, check_target, registration_id

router = APIRouter(
    prefix="/api/nodes/{node_id}/calibration", tags=["calibration"]
)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _get_session_mgr(request: Request) -> SessionManager:
    return request.app.state.calibration_sessions


def _require_node(conn, node_id: str):
    row = conn.execute(
        "SELECT * FROM nodes WHERE node_id = ? AND removed_at IS NULL", (node_id,)
    ).fetchone()
    if not row:
        raise HTTPException(404)
    return row


class StartSessionRequest(ProcedureRequest):
    device_id: str


class ReferencePointRequest(BaseModel):
    reference_value: FiniteFloat
    expected_point: int | None = None
    expected_window: int | None = None


# ── History ────────────────────────────────────────────────────

@router.get("")
def list_calibrations(
    node_id: str,
    device_id: str | None = Query(None),
    status: str | None = Query(None),
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)

    where = ["c.node_id = ?", "l.generation_id = ?"]
    params: list = [node_id, node["registration_generation"]]
    if device_id:
        where.append("c.device_id = ?")
        params.append(device_id)
    if status:
        where.append("c.status = ?")
        params.append(status)

    rows = conn.execute(
        f"""
        SELECT c.* FROM calibration_records c
        JOIN calibration_record_lifecycles l
          ON l.calibration_id = c.calibration_id
        WHERE {' AND '.join(where)}
        ORDER BY calibrated_at DESC
        """,
        params,
    ).fetchall()

    return {
        "items": [
            {
                "calibration_id": r["calibration_id"],
                "device_id": r["device_id"],
                "sensor_class": r["sensor_class"],
                "slope": r["slope"],
                "offset": r["offset"],
                "status": r["status"],
                "calibrated_at": r["calibrated_at"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
    }


@router.get("/{calibration_id}")
def get_calibration(
    node_id: str,
    calibration_id: str,
    db: SQLiteManager = Depends(get_db),
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)
    row = conn.execute(
        "SELECT c.* FROM calibration_records c "
        "JOIN calibration_record_lifecycles l "
        "ON l.calibration_id = c.calibration_id "
        "WHERE c.calibration_id = ? AND c.node_id = ? AND l.generation_id = ?",
        (calibration_id, node_id, node["registration_generation"]),
    ).fetchone()
    if not row:
        raise HTTPException(404)

    sample_set = conn.execute(
        "SELECT * FROM calibration_sample_sets WHERE calibration_id = ?",
        (calibration_id,),
    ).fetchone()

    reference_points = []
    session_context = None
    if sample_set:
        reference_points = json.loads(sample_set["reference_points_json"])
        if sample_set["session_context_json"]:
            session_context = json.loads(sample_set["session_context_json"])

    return {
        "calibration_id": row["calibration_id"],
        "device_id": row["device_id"],
        "sensor_class": row["sensor_class"],
        "slope": row["slope"],
        "offset": row["offset"],
        "status": row["status"],
        "calibrated_at": row["calibrated_at"],
        "created_at": row["created_at"],
        "reference_points": reference_points,
        "session_context": session_context,
    }


# ── Sessions ───────────────────────────────────────────────────

@router.post("/sessions", status_code=202)
def start_session(
    node_id: str,
    body: StartSessionRequest,
    db: SQLiteManager = Depends(get_db),
    sessions: SessionManager = Depends(_get_session_mgr),
):
    conn = db.get_connection()
    node = _require_node(conn, node_id)

    if body.guarded:
        check_target(conn, node_id, body.expected_registration_id, body.expected_applied_version)

    # Validate device exists and is calibratable
    ncs = conn.execute(
        "SELECT last_applied_config_version FROM node_config_state "
        "WHERE node_id = ?",
        (node_id,),
    ).fetchone()

    if ncs and ncs["last_applied_config_version"]:
        rev = conn.execute(
            "SELECT payload_json FROM node_config_revisions "
            "WHERE node_id = ? AND config_version = ?",
            (node_id, ncs["last_applied_config_version"]),
        ).fetchone()
        if rev:
            config = json.loads(rev["payload_json"])
            devices = config.get("devices", {})
            device_cfg = devices.get(body.device_id)
            if not device_cfg:
                raise HTTPException(
                    422, detail=f"Device '{body.device_id}' not in applied config"
                )
            sensor_class = device_cfg.get("type", "")
            if sensor_class not in ("analog_ph", "analog_ec"):
                raise HTTPException(
                    422, detail=f"Device type '{sensor_class}' is not calibratable"
                )
        else:
            sensor_class = "analog_ph"  # fallback
    else:
        # No applied config — allow with assumption
        sensor_class = "analog_ph"

    # 409: active session exists
    if sessions.has_active(node_id):
        raise HTTPException(
            409, detail="Active calibration session already exists for this node"
        )

    # 409: pending_apply exists for this device
    pending = conn.execute(
        "SELECT 1 FROM calibration_records "
        "WHERE node_id = ? AND device_id = ? AND status = 'pending_apply'",
        (node_id, body.device_id),
    ).fetchone()
    if pending:
        raise HTTPException(
            409,
            detail="Unresolved pending_apply calibration exists. "
            "Wait for node ack or invalidate first.",
        )

    # 409: battery node not in on_demand
    nrs = conn.execute(
        "SELECT power_policy, runtime_mode FROM node_runtime_state "
        "WHERE node_id = ?",
        (node_id,),
    ).fetchone()
    if nrs and nrs["power_policy"] in ("battery", "backup"):
        if nrs["runtime_mode"] != "on_demand":
            raise HTTPException(
                409,
                detail="Battery node must be in on_demand mode. "
                "Send on_demand command first.",
            )

    # Create calibrate command
    now = _now()
    payload = {"device": body.device_id}

    # Publish the session before the writer boundary is released. A
    # concurrent edit must see either this session or the earlier revision.
    session = None
    try:
        with db.transaction() as txn:
            if body.guarded:
                check_target(txn, node_id, body.expected_registration_id, body.expected_applied_version)
            if sessions.has_active(node_id):
                raise HTTPException(409, detail="An active session already exists.")
            if txn.execute("SELECT 1 FROM calibration_records WHERE node_id=? AND device_id=? "
                           "AND status='pending_apply'", (node_id, body.device_id)).fetchone():
                raise HTTPException(409, detail="A calibration is waiting for confirmation.")
            command = create_command(
                txn, node_id, "calibrate", payload=payload,
                created_at=datetime.fromisoformat(now.replace("Z", "+00:00")),
            )
            cmd_id = command["command_id"]

            session = sessions.create(
                node_id, body.device_id, sensor_class, cmd_id,
                node["registration_generation"], body.expected_applied_version,
            )

    except Exception:
        if session is not None and sessions.get(node_id) is session:
            sessions.destroy(node_id, session.generation_id)
        raise

    return {
        **session.to_dict(),
        "command": {
            "command_id": cmd_id,
            "delivery_status": "pending",
            "restart_expected": False,
        },
    }


@router.get("/sessions/active")
def get_active_session(
    node_id: str,
    db: SQLiteManager = Depends(get_db),
    sessions: SessionManager = Depends(_get_session_mgr),
    evidence: bool = False,
):
    node = _require_node(db.get_connection(), node_id)
    sess = sessions.get(node_id)
    if not sess or sess.generation_id not in (
        None, node["registration_generation"]
    ):
        raise HTTPException(404)
    if evidence:
        return {**sess.evidence(time.time()), "registration_id": registration_id(node["registration_generation"])}
    return sess.to_dict()


@router.post("/sessions/{session_id}/reference-points")
def add_reference_point(
    node_id: str,
    session_id: str,
    body: ReferencePointRequest,
    db: SQLiteManager = Depends(get_db),
    sessions: SessionManager = Depends(_get_session_mgr),
):
    node = _require_node(db.get_connection(), node_id)
    sess = sessions.get_by_session_id(node_id, session_id)
    if not sess or sess.generation_id not in (
        None, node["registration_generation"]
    ):
        raise HTTPException(404)

    with sess.lock:
        if sess.applied_version is not None:
            check_target(db.get_connection(), node_id, registration_id(sess.generation_id), sess.applied_version)
            proof = sess.evidence(time.time())
            if (not proof["valid_for_ms"] or body.expected_window != proof["stable_window"]
                    or body.expected_point != len(sess.reference_points)
                    or sessions.get(node_id) is not sess):
                raise HTTPException(409, detail="The reference or stable window changed.")
        elif body.expected_window is not None or body.expected_point is not None:
            raise HTTPException(409, detail="Start a revision-bound session first.")
        return _capture_point(sess, body)


def _capture_point(sess, body):
    if not sess.stability.is_stable:
        raise HTTPException(409, detail="Reading not stable")

    if len(sess.reference_points) >= 2:
        raise HTTPException(409, detail="Calibration already has 2 points")

    if sess.reference_points:
        if body.reference_value == sess.reference_points[0].reference_value:
            raise HTTPException(
                422, detail="Reference values must be different"
            )

    candidate = sess.preview_reference_point(body.reference_value)
    if sess.reference_points and not SessionManager.raw_separation_sufficient(
        sess.reference_points[0], candidate
    ):
        # Fail here rather than at save: the probe is still in the solution,
        # so the user can act on it now.
        raise HTTPException(422, detail={
            "error": "insufficient_signal_separation",
            "message": "The sensor signal did not change enough between the "
                       "two reference points. Check that the probe is in a "
                       "clearly different solution, then capture again.",
        })

    sess.confirm_reference_point(body.reference_value)
    return sess.to_dict()


@router.post("/sessions/{session_id}/save", status_code=201)
def save_calibration(
    node_id: str,
    session_id: str,
    db: SQLiteManager = Depends(get_db),
    sessions: SessionManager = Depends(_get_session_mgr),
):
    node = _require_node(db.get_connection(), node_id)
    sess = sessions.get_by_session_id(node_id, session_id)
    if not sess or sess.generation_id not in (
        None, node["registration_generation"]
    ):
        raise HTTPException(404)

    with sess.lock:
        if sessions.get(node_id) is not sess:
            raise HTTPException(409, detail="The calibration session changed.")
        return _save(node_id, db, sessions, sess)


def _save(node_id, db, sessions, sess):
    if len(sess.reference_points) != 2:
        raise HTTPException(409, detail="Exactly 2 reference points required")

    rp1, rp2 = sess.reference_points
    try:
        slope, offset = SessionManager.calculate_coefficients(rp1, rp2)
    except InsufficientSeparationError as exc:
        # Guard BEFORE any record is written. The user-facing meaning is
        # physical, not mathematical — no division-by-zero leaks out.
        raise HTTPException(422, detail={
            "error": "insufficient_signal_separation",
            "message": "The sensor signal did not change enough between the "
                       "two reference points. Rinse the probe, make sure each "
                       "solution is clearly different, and capture again.",
            "observed_separation": round(exc.observed_separation, 2),
            "required_separation": round(exc.required_separation, 2),
        })

    cal_id = f"cal_{secrets.token_hex(8)}"
    sample_set_id = f"ss_{secrets.token_hex(8)}"
    now = _now()

    save_payload = {
        "device": sess.device_id,
        "slope": slope,
        "offset": offset,
    }

    with db.transaction() as conn:
        if sess.applied_version is not None:
            check_target(conn, node_id, registration_id(sess.generation_id), sess.applied_version)
            if sessions.get(node_id) is not sess:
                raise HTTPException(409, detail="The calibration session changed.")
        conn.execute(
            """
            INSERT INTO calibration_records (
                calibration_id, node_id, device_id, sensor_class,
                slope, offset, status, calibrated_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'pending_apply', ?, ?)
            """,
            (cal_id, node_id, sess.device_id, sess.sensor_class,
             slope, offset, now, now),
        )

        conn.execute(
            """
            INSERT INTO calibration_sample_sets (
                sample_set_id, calibration_id,
                reference_points_json, session_context_json, created_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                sample_set_id,
                cal_id,
                json.dumps([rp.to_dict() for rp in sess.reference_points]),
                json.dumps({
                    "duration_seconds": sess.samples_received,
                    "total_samples": sess.samples_received,
                    **({"applied_version": sess.applied_version} if sess.applied_version is not None else {}),
                    "session_id": sess.session_id,
                }),
                now,
            ),
        )

        command = create_command(
            conn, node_id, "calibrate_save", payload=save_payload,
            calibration_id=cal_id,
            created_at=datetime.fromisoformat(now.replace("Z", "+00:00")),
        )
        cmd_id = command["command_id"]

    # Destroy session
    sessions.destroy(node_id, sess.generation_id)

    return {
        "calibration_id": cal_id,
        "device_id": sess.device_id,
        "sensor_class": sess.sensor_class,
        "slope": slope,
        "offset": offset,
        "status": "pending_apply",
        "calibrated_at": now,
        "command": {
            "command_id": cmd_id,
            "delivery_status": "pending",
            "restart_expected": False,
        },
        "reference_points": [rp.to_dict() for rp in sess.reference_points],
    }


@router.post("/sessions/{session_id}/abort")
def abort_session(
    node_id: str,
    session_id: str,
    db: SQLiteManager = Depends(get_db),
    sessions: SessionManager = Depends(_get_session_mgr),
):
    node = _require_node(db.get_connection(), node_id)
    sess = sessions.get_by_session_id(node_id, session_id)
    if not sess or sess.generation_id not in (
        None, node["registration_generation"]
    ):
        raise HTTPException(404)

    with sess.lock:
        if sessions.get(node_id) is not sess:
            raise HTTPException(409, detail="The calibration session changed.")
        return _abort(node_id, db, sessions, sess, node)


def _abort(node_id, db, sessions, sess, node):
    now = _now()
    payload = {"device": sess.device_id}

    with db.transaction() as conn:
        if (sessions.get(node_id) is not sess or
                _require_node(conn, node_id)["registration_generation"] != node["registration_generation"]):
            raise HTTPException(409, detail="The calibration session changed.")
        command = create_command(
            conn, node_id, "calibrate_abort", payload=payload,
            created_at=datetime.fromisoformat(now.replace("Z", "+00:00")),
        )
        cmd_id = command["command_id"]

    sessions.destroy(node_id, sess.generation_id)

    return {
        "session_id": sess.session_id,
        "status": "aborted",
        "command": {
            "command_id": cmd_id,
            "delivery_status": "pending",
            "restart_expected": False,
        },
    }


# ── Invalidate ─────────────────────────────────────────────────

@router.post("/{calibration_id}/invalidate")
def invalidate_calibration(
    node_id: str,
    calibration_id: str,
    db: SQLiteManager = Depends(get_db),
):
    with db.transaction() as conn:
        node = _require_node(conn, node_id)
        row = conn.execute(
            "SELECT c.* FROM calibration_records c "
            "JOIN calibration_record_lifecycles l "
            "ON l.calibration_id = c.calibration_id "
            "WHERE c.calibration_id = ? AND c.node_id = ? "
            "AND l.generation_id = ?",
            (calibration_id, node_id, node["registration_generation"]),
        ).fetchone()
        if not row:
            raise HTTPException(404)
        if row["status"] != "pending_apply":
            raise HTTPException(
                409, detail=f"Cannot invalidate: status is '{row['status']}'"
            )

        conn.execute(
            "UPDATE calibration_records SET status = 'invalid' "
            "WHERE calibration_id = ?",
            (calibration_id,),
        )

    conn = db.get_connection()
    updated = conn.execute(
        "SELECT * FROM calibration_records WHERE calibration_id = ?",
        (calibration_id,),
    ).fetchone()
    return {
        "calibration_id": updated["calibration_id"],
        "device_id": updated["device_id"],
        "sensor_class": updated["sensor_class"],
        "slope": updated["slope"],
        "offset": updated["offset"],
        "status": updated["status"],
        "calibrated_at": updated["calibrated_at"],
        "created_at": updated["created_at"],
    }

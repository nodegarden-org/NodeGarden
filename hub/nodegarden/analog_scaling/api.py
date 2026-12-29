"""Analog scaling API.

/api/nodes/{node_id}/devices/{device_id}/analog-scaling

Derives raw ADC anchors (v_min/v_max) for a config-parametrised analog
device from two live readings, then pushes a new config revision through
the normal config path. See CONTRACT_FREEZE_custom_types.md §9.
"""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field, FiniteFloat

from ..api.deps import get_db
from ..db.sqlite import SQLiteManager
from ..lifecycle import influx_generation_filter
from .session import ANCHORS
from ..calibration.procedure import ProcedureRequest, check_target, registration_id

router = APIRouter(tags=["analog-scaling"])

SUPPORTED_TYPES = {"analog_soil", "generic_analog"}
DEFAULT_MAX_AGE_SECONDS = 60

# Preset per type: (out_at_dry, out_at_wet, unit).
# analog_soil convention: dry = 0 %, wet = 100 %.
_PRESETS = {
    "analog_soil": (0.0, 100.0, "%"),
}


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(ts: str) -> datetime:
    # InfluxDB returns e.g. 2026-06-21T14:32:00Z or with fractional seconds
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _get_manager(request: Request):
    return request.app.state.analog_scaling


def _get_influx(request: Request):
    return request.app.state.influxdb


def _load_current_config(conn, node_id):
    """Return (desired_config_dict | None)."""
    ncs = conn.execute(
        "SELECT desired_config_version FROM node_config_state WHERE node_id = ?",
        (node_id,),
    ).fetchone()
    if not ncs or not ncs["desired_config_version"]:
        return None
    rev = conn.execute(
        "SELECT payload_json FROM node_config_revisions "
        "WHERE node_id = ? AND config_version = ?",
        (node_id, ncs["desired_config_version"]),
    ).fetchone()
    if not rev:
        return None
    import json
    return json.loads(rev["payload_json"])


def _require_supported_device(conn, node_id, device_id):
    """Return (config, device_type). Raises HTTPException on any problem."""
    node = conn.execute(
        "SELECT registration_generation, generation_required FROM nodes "
        "WHERE node_id = ? AND removed_at IS NULL", (node_id,)
    ).fetchone()
    if not node:
        raise HTTPException(404, detail="node not found")

    config = _load_current_config(conn, node_id)
    if config is None:
        raise HTTPException(409, detail={"error": "device_not_configured",
            "message": "Node has no current config"})

    devices = config.get("devices") or {}
    dev = devices.get(device_id)
    if dev is None:
        raise HTTPException(409, detail={"error": "device_not_configured",
            "message": f"Device '{device_id}' is not in the current config"})

    dev_type = dev.get("type")
    if dev_type not in SUPPORTED_TYPES:
        raise HTTPException(422, detail={"error": "unsupported_type",
            "message": f"Analog scaling supports {sorted(SUPPORTED_TYPES)}, "
                       f"device is '{dev_type}'"})
    return config, dev_type, node


def _get_latest_raw(influxdb, node_id, measurement_id, registration):
    """Latest raw + reading time via InfluxDB LAST. Returns dict|None.

    None means: InfluxDB unavailable OR no data point exists.
    """
    q = (
        f'SELECT LAST("raw") AS "raw", "value" '
        f'FROM {influxdb.measurement_ref("sensor_data")} '
        f"WHERE \"node_id\" = '{node_id}' "
        f"AND {influx_generation_filter(registration)} "
        f"AND \"measurement_id\" = '{measurement_id}'"
    )
    result = influxdb.query(q)
    if result is None:
        return None
    for r in result.get("results", []):
        for series in r.get("series", []):
            cols = series["columns"]
            for row in series.get("values", []):
                point = dict(zip(cols, row))
                if point.get("raw") is None:
                    continue
                return {"raw": point["raw"], "time": point.get("time")}
    return None


# ── Status ─────────────────────────────────────────────────────

@router.get("/api/nodes/{node_id}/devices/{device_id}/analog-scaling")
def get_scaling_session(node_id: str, device_id: str, request: Request,
                        db: SQLiteManager = Depends(get_db), evidence: bool = False):
    conn = db.get_connection()
    _config, dev_type, node = _require_supported_device(conn, node_id, device_id)
    mgr = _get_manager(request)
    sess = mgr.get(node_id, device_id, node["registration_generation"]) or {}
    # Expose the actual captured anchor data (raw, reading_time, captured_at)
    # under `anchors`; `captured` stays a simple bool map for convenience.
    anchors = {a: sess.get(a) for a in ANCHORS}
    captured = {a: (anchors[a] is not None) for a in ANCHORS}
    extra = {}
    if evidence:
        row = conn.execute("SELECT last_applied_config_version FROM node_config_state WHERE node_id=?",
                           (node_id,)).fetchone()
        latest = _get_latest_raw(_get_influx(request), node_id, device_id, node)
        reading = None
        if latest:
            try:
                age = (datetime.now(timezone.utc) - _parse_iso(latest["time"])).total_seconds()
                reading = {"reading_time": latest["time"], "raw": latest["raw"], "age_seconds": age}
            except (ValueError, TypeError, AttributeError, KeyError):
                pass
        extra = {
            "latest": reading,
            "registration_id": registration_id(node["registration_generation"]),
            "applied_version": row["last_applied_config_version"] if row else None,
            "anchor_version": sess.get("_applied_version"),
        }
    return {
        "node_id": node_id,
        "device_id": device_id,
        "device_type": dev_type,
        **extra,
        "anchors": anchors,
        "captured": captured,
        "ready_to_apply": all(captured.values()),
    }


# ── Capture ────────────────────────────────────────────────────

class CaptureRequest(ProcedureRequest):
    expected_reading_time: str | None = None
    expected_raw: FiniteFloat | None = None
    point: str = Field(description="Anchor to capture: dry or wet")
    max_age_seconds: int = Field(default=DEFAULT_MAX_AGE_SECONDS, ge=1)


@router.post("/api/nodes/{node_id}/devices/{device_id}/analog-scaling/capture",
             status_code=201)
def capture_anchor(node_id: str, device_id: str, body: CaptureRequest,
                   request: Request, db: SQLiteManager = Depends(get_db)):
    if body.point not in ANCHORS:
        raise HTTPException(422, detail=f"point must be one of {list(ANCHORS)}")

    conn = db.get_connection()
    _config, dev_type, node = _require_supported_device(conn, node_id, device_id)

    # For single-output analog devices, measurement_id == device_id.
    influxdb = _get_influx(request)
    latest = _get_latest_raw(influxdb, node_id, device_id, node)
    if latest is None:
        raise HTTPException(409, detail={"error": "no_raw",
            "message": "No raw reading available for this device yet"})

    # Freshness guard
    reading_time = latest.get("time")
    if reading_time:
        try:
            age = (datetime.now(timezone.utc) - _parse_iso(reading_time)).total_seconds()
        except (ValueError, TypeError):
            age = None
    else:
        age = None

    if age is None or age < 0 or age > body.max_age_seconds:
        raise HTTPException(409, detail={
            "error": "stale_reading",
            "message": "Latest raw reading is too old for a safe capture. "
                       "Trigger an on-demand read and retry.",
            "age_seconds": round(age, 1) if age is not None else None,
            "max_age_seconds": body.max_age_seconds,
        })

    mgr = _get_manager(request)
    if body.guarded:
        check_target(conn, node_id, body.expected_registration_id, body.expected_applied_version)
        if (age > DEFAULT_MAX_AGE_SECONDS or reading_time != body.expected_reading_time
                or latest["raw"] != body.expected_raw
                or registration_id(node["registration_generation"]) != body.expected_registration_id):
            raise HTTPException(409, detail="The reading changed. Check the latest reading.")
        if body.point == "wet":
            session = mgr.get(node_id, device_id, node["registration_generation"]) or {}
            first = session.get("dry")
            if (session.get("_applied_version") != body.expected_applied_version
                    or not first or _parse_iso(reading_time) <= _parse_iso(first["captured_at"])):
                raise HTTPException(409, detail="A new reading is required after the first capture.")
    mgr.capture(
        node_id, device_id, body.point, latest["raw"], reading_time,
        node["registration_generation"], body.expected_applied_version,
    )

    return {
        "node_id": node_id, "device_id": device_id,
        "point": body.point, "raw": latest["raw"],
        "reading_time": reading_time, "age_seconds": round(age, 1),
    }


# ── Apply ──────────────────────────────────────────────────────

class ApplyRequest(ProcedureRequest):
    expected_anchors: dict | None = None
    # Anchor-tied output targets. Named out_dry/out_wet (NOT out_min/out_max)
    # on purpose: out_min/out_max are the raw-sorted RESULT params and must
    # not be confused with per-anchor target outputs. The code maps each
    # anchor's target to the correct result param by raw ordering.
    out_dry: FiniteFloat | None = Field(default=None, description="Target output at the dry anchor")
    out_wet: FiniteFloat | None = Field(default=None, description="Target output at the wet anchor")
    unit: str | None = None


@router.post("/api/nodes/{node_id}/devices/{device_id}/analog-scaling/apply")
def apply_scaling(node_id: str, device_id: str, body: ApplyRequest,
                  request: Request, db: SQLiteManager = Depends(get_db)):
    conn = db.get_connection()
    config, dev_type, node = _require_supported_device(conn, node_id, device_id)

    # Config must be in_sync before we patch. The raw values were read from
    # the *running* node (its applied config). If desired != applied
    # (pending_delivery / pending_ack / rejected / unknown), patching the
    # desired config would compute anchors against a config base the node
    # isn't actually running. Refuse until the node has converged.
    ncs = conn.execute(
        "SELECT sync_status FROM node_config_state WHERE node_id = ?",
        (node_id,),
    ).fetchone()
    sync_status = ncs["sync_status"] if ncs else "unknown"
    if sync_status != "in_sync":
        raise HTTPException(409, detail={
            "error": "config_not_in_sync",
            "message": "Node config must be in_sync before applying analog "
                       "scaling. Current status: " + sync_status,
            "sync_status": sync_status,
        })

    mgr = _get_manager(request)
    sess = mgr.get(node_id, device_id, node["registration_generation"]) or {}
    missing = [a for a in ANCHORS if a not in sess]
    if missing:
        raise HTTPException(409, detail={"error": "incomplete",
            "message": f"Missing anchor(s): {', '.join(missing)}"})

    if body.guarded or sess.get("_applied_version") is not None:
        check_target(conn, node_id, body.expected_registration_id, body.expected_applied_version)
        if (registration_id(node["registration_generation"]) != body.expected_registration_id
                or sess.get("_applied_version") != body.expected_applied_version
                or body.expected_anchors != {a: sess[a] for a in ANCHORS}):
            raise HTTPException(409, detail="Your captured readings changed. Review the range again.")

    raw_dry = sess["dry"]["raw"]
    raw_wet = sess["wet"]["raw"]

    if raw_dry == raw_wet:
        raise HTTPException(422, detail={"error": "raw_equality",
            "message": "dry and wet raw readings are identical — no scale "
                       "can be derived"})

    # Resolve per-anchor output targets. out_dry = target output at the dry
    # anchor, out_wet = target output at the wet anchor. These are mapped to
    # the raw-sorted result params (out_min/out_max) further down.
    if dev_type in _PRESETS:
        p_dry, p_wet, p_unit = _PRESETS[dev_type]
        out_at_dry = body.out_dry if body.out_dry is not None else p_dry
        out_at_wet = body.out_wet if body.out_wet is not None else p_wet
        unit = body.unit if body.unit is not None else p_unit
    else:
        # generic_analog — no preset, all required
        if body.out_dry is None or body.out_wet is None or not body.unit:
            raise HTTPException(422, detail={"error": "params_required",
                "message": "generic_analog requires out_dry, out_wet and unit"})
        out_at_dry, out_at_wet, unit = body.out_dry, body.out_wet, body.unit

    if body.guarded:
        if dev_type in _PRESETS and (out_at_dry, out_at_wet, unit) != _PRESETS[dev_type]:
            raise HTTPException(422, detail="Soil moisture requires dry 0% and wet 100%.")
        if out_at_dry == out_at_wet or not unit.strip():
            raise HTTPException(422, detail="Use two different values and a unit.")

    # Pair by RAW ORDERING, not by anchor label. Each anchor carries its
    # own target output (out_at_dry / out_at_wet). Sort the two raws:
    # v_min is the lower raw, v_max the higher. The output that travels
    # with the lower-raw anchor becomes out_min; the higher-raw anchor's
    # output becomes out_max. This guarantees v_min<->out_min and
    # v_max<->out_max as the config contract requires. Inverted output
    # ranges (out_min>out_max) fall out naturally for capacitive soil
    # sensors, where the dry reading has the higher raw.
    if raw_dry < raw_wet:
        v_min, v_max = raw_dry, raw_wet
        params_out_min, params_out_max = out_at_dry, out_at_wet
    else:
        v_min, v_max = raw_wet, raw_dry
        params_out_min, params_out_max = out_at_wet, out_at_dry

    new_params = {
        "v_min": v_min, "v_max": v_max,
        "out_min": params_out_min, "out_max": params_out_max,
        "unit": unit,
    }

    # Merge params into the current config and re-push through the normal
    # config path (which re-validates via validate()).
    import copy
    new_config = copy.deepcopy(config)
    new_config.setdefault("devices", {})
    new_config["devices"].setdefault(device_id, {})
    new_config["devices"][device_id]["params"] = new_params

    from ..onboarding.api import ConfigBody, push_config
    if body.guarded:
        new_config["edit"] = {
            "registration_id": body.expected_registration_id,
            "applied_version": body.expected_applied_version,
            "desired_version": body.expected_applied_version,
            "section": "scaling", "device_id": device_id,
        }
    body_model = ConfigBody(**new_config)
    if body.guarded:
        from ..onboarding.api import push_scaling
        result = push_scaling(node_id, body_model, db, request)
    else:
        result = push_config(node_id, body_model, db)

    # Clear the session on success — anchors consumed.
    mgr.clear(node_id, device_id, expected=sess)

    # push_config returns a JSONResponse; surface its body as a parsed
    # object, not a stringified blob.
    config_push = None
    if hasattr(result, "body"):
        try:
            import json as _json
            config_push = _json.loads(result.body)
        except (ValueError, TypeError):
            config_push = None

    return {
        "applied": True,
        "device_id": device_id,
        "params": new_params,
        "config_push": config_push,
    }


# ── Reset ──────────────────────────────────────────────────────

@router.delete("/api/nodes/{node_id}/devices/{device_id}/analog-scaling",
               status_code=204)
def reset_scaling_session(node_id: str, device_id: str, request: Request):
    _get_manager(request).clear(node_id, device_id)

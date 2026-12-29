"""
Health check endpoint.

GET /api/health

Status code reflects whether the hub can serve requests at all:
- 200 OK  — SQLite is reachable. Hub is functional, even if MQTT or
            InfluxDB are degraded (the hub recovers autonomously).
- 503     — SQLite is broken. Core dependency is gone, restart needed.

The response body always carries the Hub's release version and detailed
component states for monitoring and the frontend status badge. The version
is the Hub application version, not the ESP32 firmware version.

Docker's healthcheck uses HTTP status only (urlopen raises on 503).
Application monitoring and the frontend status badge should use the
JSON body for finer detail.

Status taxonomy:
    healthy    — all three components OK
    degraded   — sqlite OK, but MQTT and/or InfluxDB down (self-healing)
    unhealthy  — sqlite down (operator intervention likely needed)
"""

import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..version import hub_version

log = logging.getLogger(__name__)

router = APIRouter()


def _check_component(name: str, fn) -> bool:
    """Run a component health check, log on failure, never raise."""
    try:
        return bool(fn())
    except Exception as e:
        log.warning("%s health check raised: %s", name, e)
        return False


@router.get("/api/health")
async def health(request: Request):
    """Hub health check.

    Components:
    - sqlite:    can we query schema_version?            (critical)
    - mqtt:      is the MQTT client connected?           (degraded if down)
    - influxdb:  can we ping the time-series database?   (degraded if down)
    """
    app = request.app

    sqlite_ok = _check_component(
        "sqlite", lambda: app.state.db.check_health()
    )
    mqtt_ok = _check_component(
        "mqtt", lambda: app.state.mqtt.is_connected
    )
    influxdb_ok = _check_component(
        "influxdb", lambda: app.state.influxdb.check_health()
    )

    # Map components to (status_string, is_degraded_reason)
    components = {
        "sqlite": "ok" if sqlite_ok else "error",
        "mqtt": "connected" if mqtt_ok else "disconnected",
        "influxdb": "ok" if influxdb_ok else "unreachable",
    }

    # Collect human-readable reasons for degraded/unhealthy state
    degraded_reasons: list[str] = []
    if not sqlite_ok:
        degraded_reasons.append("sqlite_unreachable")
    if not mqtt_ok:
        degraded_reasons.append("mqtt_disconnected")
    if not influxdb_ok:
        degraded_reasons.append("influxdb_unreachable")

    # Overall status — HTTP 503 only when SQLite is gone
    if not sqlite_ok:
        status = "unhealthy"
        http_code = 503
    elif mqtt_ok and influxdb_ok:
        status = "healthy"
        http_code = 200
    else:
        status = "degraded"
        http_code = 200

    body = {
        "status": status,
        "version": hub_version(),
        "components": components,
        "degraded_reasons": degraded_reasons,
        "timestamp": datetime.now(timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        ),
    }

    return JSONResponse(status_code=http_code, content=body)

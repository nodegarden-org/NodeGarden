"""Dedicated Fleet read-model endpoint."""

from fastapi import APIRouter, Depends, Query, Request

from .deps import get_calibration_sessions, get_db, get_influxdb
from ..db.influxdb import InfluxDBClient
from ..db.sqlite import SQLiteManager
from ..fleet.models import FleetResponse
from ..fleet.service import build_fleet_response


router = APIRouter(prefix="/api/fleet", tags=["fleet"])


@router.get("", response_model=FleetResponse)
def get_fleet(
    request: Request,
    attention: bool = Query(False),
    db: SQLiteManager = Depends(get_db),
    influxdb: InfluxDBClient = Depends(get_influxdb),
    calibration_sessions=Depends(get_calibration_sessions),
):
    """Return the backend-owned Fleet operator verdict read model."""
    return build_fleet_response(
        db.get_connection(),
        influxdb,
        calibration_sessions,
        request.app.state.firmware_store,
        attention=attention,
    )

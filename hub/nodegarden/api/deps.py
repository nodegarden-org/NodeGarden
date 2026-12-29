"""
Shared FastAPI dependencies.

Provides database connections to route handlers via
FastAPI's dependency injection.
"""

from fastapi import Request

from ..db.influxdb import InfluxDBClient
from ..db.sqlite import SQLiteManager


def get_db(request: Request) -> SQLiteManager:
    """Get the SQLite manager from app state."""
    return request.app.state.db


def get_influxdb(request: Request) -> InfluxDBClient:
    """Get the InfluxDB client from app state."""
    return request.app.state.influxdb


def get_calibration_sessions(request: Request):
    """Get the in-memory calibration session manager."""
    return request.app.state.calibration_sessions

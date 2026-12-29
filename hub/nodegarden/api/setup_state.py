"""Hub-wide Overview first-run state.

The completion timestamp lives in the existing ``hub_settings`` table. The
dedicated endpoint keeps completion idempotent and assigns Hub time instead of
letting generic settings consumers manufacture the timestamp.
"""

import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from .deps import get_db
from ..db.sqlite import SQLiteManager


router = APIRouter(prefix="/api/setup-state", tags=["setup-state"])

_SETTING_KEY = "first_run_completed_at"
_DESCRIPTION = "Hub-wide completion time for the Overview first-run welcome."


class SetupStateResponse(BaseModel):
    first_run_completed_at: str | None
    has_gardens: bool
    has_provisioned_nodes: bool
    show_first_run: bool


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_completion(conn) -> str | None:
    row = conn.execute(
        "SELECT value_json FROM hub_settings WHERE setting_key = ?",
        (_SETTING_KEY,),
    ).fetchone()
    if row is None:
        return None
    value = json.loads(row["value_json"])
    return value if isinstance(value, str) else None


def _setup_state(conn) -> SetupStateResponse:
    completed_at = _read_completion(conn)
    has_gardens = conn.execute("SELECT 1 FROM gardens LIMIT 1").fetchone() is not None
    has_provisioned_nodes = conn.execute(
        "SELECT 1 FROM nodes WHERE provisioning_state = 'provisioned' "
        "AND removed_at IS NULL LIMIT 1"
    ).fetchone() is not None
    return SetupStateResponse(
        first_run_completed_at=completed_at,
        has_gardens=has_gardens,
        has_provisioned_nodes=has_provisioned_nodes,
        show_first_run=(
            completed_at is None
            and not has_gardens
            and not has_provisioned_nodes
        ),
    )


@router.get("", response_model=SetupStateResponse)
def get_setup_state(db: SQLiteManager = Depends(get_db)) -> SetupStateResponse:
    return _setup_state(db.get_connection())


@router.post("/complete", response_model=SetupStateResponse)
def complete_setup_state(db: SQLiteManager = Depends(get_db)) -> SetupStateResponse:
    now = _now_iso()
    with db.transaction() as conn:
        current = _read_completion(conn)
        if current is None:
            conn.execute(
                """
                INSERT INTO hub_settings (
                    setting_key, value_json, description, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(setting_key) DO UPDATE SET
                    value_json = excluded.value_json,
                    description = excluded.description,
                    updated_at = excluded.updated_at
                """,
                (_SETTING_KEY, json.dumps(now), _DESCRIPTION, now, now),
            )
    return _setup_state(db.get_connection())

"""WiringPlanner API — compute a plan, read the installed one.

Two endpoints and no third. Planning is a computation, not a resource: there
is no plan to create, update or delete independently of a config revision,
because a plan with its own lifecycle would be a second description of the
same physical node, free to drift from the config it was built with.

    POST /api/nodes/{node_id}/wiring-plan          compute (a preview; writes
                                                   nothing, sends nothing)
    GET  /api/nodes/{node_id}/wiring-plan/current  the plan for the APPLIED
                                                   config revision

Applying a plan goes through the existing config path
-----------------------------------------------------
There is deliberately no "apply wiring" call. ``POST /api/nodes/{id}/config``
takes the same planner request, recomputes the plan hub-side and stores it next
to the revision it creates — reusing the delivery, ACK, retry and rejection
lifecycle that already exists rather than growing a parallel one beside it.

The hub recomputes rather than trusting a submitted plan. A plan blob that
arrived over the network is a set of GPIO assignments somebody else chose, and
checking one as thoroughly as producing one costs more than producing it.
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException

from ..api.deps import get_db
from ..db.sqlite import SQLiteManager
from ..node_detail.registration import registration_id
from . import errors as err
from .persistence import current_plan
from .service import WiringPlanRequest, build_plan, refusal_response, served_plan

router = APIRouter(tags=["wiring-plan"])


@router.post("/api/nodes/{node_id}/wiring-plan")
def preview_wiring_plan(node_id: str, body: WiringPlanRequest,
                        db: SQLiteManager = Depends(get_db)):
    """Compute a plan without creating a config revision or touching the node.

    The returned ``plan_fingerprint`` is what the client hands back on apply so
    the hub can tell whether the wiring it is about to store is still the
    wiring the user was shown.
    """
    try:
        return served_plan(build_plan(db.get_connection(), node_id, body))
    except err.PlannerRefusal as refusal:
        return refusal_response(refusal)


@router.get("/api/nodes/{node_id}/wiring-plan/current")
def get_current_wiring_plan(
    node_id: str, db: SQLiteManager = Depends(get_db), detail: bool = False,
):
    """The plan for the node's applied config revision, or a truthful absence.

    A node configured through the old manual editor has no plan and is never
    given an inferred one: what the hub knows about it is a pin number someone
    typed, not how the hardware was matched or where the resistor went.
    """
    conn = db.get_connection()
    with db.snapshot() if detail else nullcontext():
        node = conn.execute(
            "SELECT * FROM nodes WHERE node_id = ? AND removed_at IS NULL",
            (node_id,),
        ).fetchone()
        if not node:
            raise HTTPException(404)
        status, config_version, plan = current_plan(conn, node_id)
        result = {
            "node_id": node_id,
            "status": status,
            "config_version": config_version,
            "wiring_plan": served_plan(plan),
        }
        if detail:
            result.update(
                registration_id=registration_id(node["registration_generation"]),
                generated_at=datetime.now(timezone.utc).isoformat(),
            )
        return result

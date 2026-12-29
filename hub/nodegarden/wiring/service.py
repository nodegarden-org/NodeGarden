"""Planning a node: the one path both the preview and the apply call take.

Preview and apply must not be able to disagree about what a plan is, so they
do not have two code paths in which to disagree. Everything node-shaped —
which board, what the node discovered, what is already installed — is resolved
here, once, and the planner itself stays a pure function of board truth,
recipe truth and the request.
"""

from __future__ import annotations

import json

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import errors as err
from .model import plan_fingerprint
from .persistence import current_plan
from .planner import plan_standard


def served_plan(plan):
    """A plan as the API hands it out: the stored document plus its identity.

    The fingerprint is attached here rather than built into the plan because it
    is transport, not content. Storing it would put a derived value inside the
    historical record — and every plan written before this existed would then
    be a document missing a field its own schema claimed to have.
    """
    if plan is None:
        return None
    return {**plan, "plan_fingerprint": plan_fingerprint(plan)}


class MatchProvenanceBody(BaseModel):
    """Why the client believes this hardware is this recipe.

    Deliberately not the finished provenance record: the hub builds that
    itself. What arrives here is the CLAIM — the method, plus whatever that
    method has to be checked against in the catalog. An ``auto_detected``
    claim carries nothing at all, because nothing the client could attach
    would make it more true; the hub checks its own discovery evidence.
    """
    match_method: str
    reference: dict | None = None
    visual_profile: str | None = None


class PlannedDeviceBody(BaseModel):
    """One PHYSICAL device the user has, not one measurement they want.

    ``instance_key`` is stable identity for one physical thing, and it is what
    keeps two DS18B20 probes two devices. Nothing here is deduplicated by
    recipe_id — that would silently merge two probes into one, and the user
    would find out by having one temperature where they expected two.

    It is also the planner's tie-break when two devices want the same class of
    resource, so it is a meaningful handle rather than an arbitrary one.
    """
    instance_key: str
    recipe_id: str
    recipe_version: int
    match_provenance: MatchProvenanceBody
    operational_settings: dict = Field(default_factory=dict)


class WiringPlanRequest(BaseModel):
    devices: list[PlannedDeviceBody] = Field(default_factory=list)
    # Not garden policy: the planner needs it only to validate the intervals it
    # projects against the same rules the apply path will enforce, so it can
    # never return a plan the config validator would later reject.
    power_policy: str = "wired"
    # Prefer the installed plan's device ids and pins where they are still
    # valid, so adding one sensor does not rewire the others.
    preserve_existing: bool = True


def node_row(conn, node_id):
    node = conn.execute(
        """
        SELECT board_profile_id, board_identity_source, has_camera,
               has_microsd, psram_size, discovered_hardware_json
        FROM nodes WHERE node_id = ? AND removed_at IS NULL
        """,
        (node_id,),
    ).fetchone()
    if node is None:
        raise HTTPException(404)
    return node


def runtime_facts(node):
    """Per-node discovery facts that resolve conditional pin restrictions.

    The board says a pin is shared with the SD slot; these say whether this
    particular node has a card in it. Absent facts stay absent — the board
    model treats unknown as "still restricted", which is the only safe reading
    when a wrong answer means a sensor quietly fighting the SD card for a pin.
    """
    keys = node.keys()
    facts = {}
    if "has_camera" in keys:
        facts["has_camera"] = bool(node["has_camera"])
    if "has_microsd" in keys:
        facts["has_microsd"] = bool(node["has_microsd"])
    if "psram_size" in keys and node["psram_size"] is not None:
        facts["has_psram"] = node["psram_size"] > 0
    return facts


def discovered_hardware(node):
    """The node's own discovery report, as the planner reads it.

    This is the hub's evidence for an ``auto_detected`` match, and it is the
    reason such a match cannot simply be asserted by a client.
    """
    raw = node["discovered_hardware_json"]
    if not raw:
        return None
    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    found = payload.get("discovered")
    return found if isinstance(found, dict) else None


def build_plan(conn, node_id, request: WiringPlanRequest):
    """Compute the plan for a node. Reads; writes nothing.

    The board comes from the node, never from the client: a client that could
    name the board could plan against a board the node is not.
    """
    node = node_row(conn, node_id)
    previous = None
    if request.preserve_existing:
        _status, _version, previous = current_plan(conn, node_id)

    plan = plan_standard(
        node_id=node_id,
        board_profile_id=node["board_profile_id"],
        board_identity_source=node["board_identity_source"],
        requests=[entry.model_dump() for entry in request.devices],
        runtime_facts=runtime_facts(node),
        discovered=discovered_hardware(node),
        power_policy=request.power_policy,
        previous_plan=previous,
    )

    # A stored, scaled probe is not a recipe default. Keep its range on
    # preview and on apply only when the physical binding is unchanged.
    if previous and previous.get("board") == plan["board"]:
        old = {entry["device_id"]: entry for entry in previous["devices"]}
        for item in plan["devices"]:
            key = item["device_id"]
            if item["device_type"] in ("analog_soil", "generic_analog") and old.get(key) == item:
                source = previous["config_devices"][key]
                if source.get("params") and {k: v for k, v in source.items() if k != "params"} == plan["config_devices"][key]:
                    plan["config_devices"][key] = source
    return plan


def refusal_response(refusal: err.PlannerRefusal) -> JSONResponse:
    """The one wire shape for a refusal, shared by every endpoint that plans.

    422 rather than 400: the request was well formed and the hub understood it
    perfectly — it is the combination of hardware and board that cannot be
    built, which is a different thing for a client to handle.
    """
    return JSONResponse(status_code=422, content={"errors": refusal.errors})

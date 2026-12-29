"""Reading and writing WiringPlans on config revisions.

There is no plan lifecycle. A plan is written in the same statement that writes
the config revision it produced, and "which plan is installed" is answered by
asking which revision is applied. That is the whole design: two lifecycles that
had to be kept in step would eventually not be, and the one that drifted would
be the one describing physical wires.
"""

from __future__ import annotations

import json

# Why a node has no plan to show. Distinguished because they call for
# completely different words on screen — one is "this node was set up before
# wiring plans existed", the other is "this node has no config at all".
PLAN_PRESENT = "present"
PLAN_LEGACY_REVISION = "legacy_config_without_wiring_plan"
PLAN_NO_APPLIED_CONFIG = "no_applied_config"


def load_plan(conn, node_id, config_version):
    """The plan stored on one revision, or None. Generation-scoped.

    Scoped to the node's CURRENT generation on purpose: after a reassociation
    the previous generation's plan is history, not a description of what is
    plugged into the board now, and returning it would present old wiring as
    the current setup.
    """
    row = conn.execute(
        """
        SELECT r.wiring_plan_json
        FROM node_config_revisions r
        JOIN node_config_revision_lifecycles l
          ON l.node_id = r.node_id AND l.config_version = r.config_version
        JOIN nodes n
          ON n.node_id = r.node_id AND n.registration_generation = l.generation_id
        WHERE r.node_id = ? AND r.config_version = ? AND n.removed_at IS NULL
        """,
        (node_id, config_version),
    ).fetchone()
    if row is None or row["wiring_plan_json"] is None:
        return None
    return json.loads(row["wiring_plan_json"])


def current_plan(conn, node_id):
    """The plan for the node's APPLIED config revision.

    Returns ``(status, config_version, plan)``. A legacy revision reports its
    version with a null plan rather than pretending no config exists — "there
    is a config and it predates wiring plans" is a different thing to say than
    "there is no config".
    """
    state = conn.execute(
        "SELECT last_applied_config_version FROM node_config_state "
        "WHERE node_id = ?",
        (node_id,),
    ).fetchone()
    if state is None or state["last_applied_config_version"] is None:
        return PLAN_NO_APPLIED_CONFIG, None, None

    version = state["last_applied_config_version"]
    plan = load_plan(conn, node_id, version)
    if plan is None:
        return PLAN_LEGACY_REVISION, version, None
    return PLAN_PRESENT, version, plan


def serialize_plan(plan):
    """Storage form. Sorted keys so a stored plan is byte-comparable."""
    return json.dumps(plan, sort_keys=True, separators=(",", ":"))

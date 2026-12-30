"""
Onboarding finalization.

Centralized helper for promoting a node from
'discovered'/'onboarding' → 'provisioned'.

Called from four places:
  1. Config-ack handler — after applied ack arrives
  2. Nodes PATCH endpoint — after garden_id is assigned
  3. Startup reconciliation — for nodes that got stuck across restarts
  4. The provisioning confirmation fallback (``confirm_config_observed``):
     a live session's hello reports the configuration the node runs

Promotion preconditions (ALL must be true):
  - provisioning_state is 'discovered' or 'onboarding'
  - garden_id IS NOT NULL (SQLite CHECK requires this)
  - node_config_state belongs to the active registration and is 'in_sync'
  - node_config_state.last_applied_config_version =
    node_config_state.desired_config_version

If any precondition fails, the function is a silent no-op. Callers
can call it freely after any event that might satisfy the conditions.

A promotion changes the node's registration as the OTA session grant sees
it (F1-B §4.5.2: a provisioned node whose live hello says unprovisioned is
``recovery_pending``), so the grant is recomputed here, in the caller's
transaction. A caller with an MQTT transport publishes it after its commit
when this returns True (``SessionHandler.publish_live_grant``).
"""

import logging
import sqlite3

from ..ota.session import recompute_grant

log = logging.getLogger(__name__)


def try_finalize_onboarding(
    conn: sqlite3.Connection,
    node_id: str,
    now_iso: str,
    ws_manager=None,
) -> bool:
    """Attempt to promote a node to 'provisioned'.

    Returns True if promotion happened in this call, False otherwise.
    Safe to call multiple times — idempotent.

    The caller manages the transaction. Promotion reconciles
    grants and removed outputs without committing or rolling back.
    """
    node = conn.execute(
        """
        SELECT n.provisioning_state, n.garden_id, n.name,
               ncs.sync_status,
               ncs.desired_config_version,
               ncs.last_applied_config_version
        FROM nodes n
        JOIN node_config_state ncs ON n.node_id = ncs.node_id
            AND n.registration_generation = ncs.generation_id
        WHERE n.node_id = ? AND n.removed_at IS NULL
        """,
        (node_id,),
    ).fetchone()

    if not node:
        return False

    # Already provisioned → no-op
    if node["provisioning_state"] == "provisioned":
        return False

    # State must be in the promotable range
    if node["provisioning_state"] not in ("discovered", "onboarding"):
        return False

    # Hard precondition from SQLite CHECK constraint
    if node["garden_id"] is None:
        return False

    # Config must be in sync at the desired version
    if node["sync_status"] != "in_sync":
        return False
    if (
        node["desired_config_version"] is None
        or node["last_applied_config_version"] != node["desired_config_version"]
    ):
        return False

    # All preconditions met — promote
    conn.execute(
        """
        UPDATE nodes SET
            provisioning_state = 'provisioned',
            provisioned_at = COALESCE(provisioned_at, ?),
            updated_at = ?
        WHERE node_id = ?
        """,
        (now_iso, now_iso, node_id),
    )
    # Same transaction: once this promotion commits, the stored grant no
    # longer describes the old registration, and a rollback undoes both.
    recompute_grant(conn, node_id)
    from ..alerts.evidence import reconcile_applied
    reconcile_applied(conn, node_id)

    log.info(
        "Node %s (%s) → provisioned (garden_id=%s, config v%s)",
        node_id,
        node["name"] or "unnamed",
        node["garden_id"],
        node["desired_config_version"],
    )

    if ws_manager is not None:
        try:
            from ..ws.events import emit_node_provisioned
            emit_node_provisioned(ws_manager, {
                "node_id": node_id,
                "name": node["name"],
                "garden_id": node["garden_id"],
                "config_version": node["desired_config_version"],
                "provisioned_at": now_iso,
            })
        except Exception:
            log.exception(
                "Failed to emit node_provisioned WS event for %s",
                node_id,
            )

    return True


def confirm_config_observed(
    conn: sqlite3.Connection,
    node_id: str,
    hello: dict,
    now_iso: str,
) -> bool:
    """The provisioning confirmation fallback (ARCHITECTURE_HAPPY_PATH.md,
    "Provisioning confirmation fallback"; HUB_CONTRACT_EXTRACTION.md §4.11)
    over the session hello (issue #48, R4e).

    When the onboarding ACK says nothing definite (``nvs_write_uncertain``),
    or is lost, the node's next boot runs whatever its store selected. A
    live session's hello (its connection proved by the challenge) reporting
    ``provisioned`` with ``cfg`` is the node's own statement of the
    configuration it runs and of the provisioned command topic it now
    subscribes to. It confirms a configuration only when it is positive
    evidence for this registration:

      * the node is in onboarding ('discovered' / 'onboarding'), not removed;
      * cfg.node_generation is the registration generation, and the config
        state belongs to that generation;
      * cfg.config_version is a configuration the Hub actually sent to this
        node under that generation (a config command row with a send), and
        newer than any version already confirmed.

    Then that version is recorded applied (confirmation_source
    'traffic_observed', never 'cmd_ack': no ACK is invented, a terminal
    command's own history is left as it was), in sync when it is the desired
    one, and onboarding is finalized as on an applied ACK. A config command
    of this generation still in flight (pending / sent: an operator's retry,
    a redelivery) for that version or an older one is superseded: the node
    already runs it, and would refuse it as config_version_not_newer, whose
    ACK would then mark the confirmed configuration rejected. Returns True
    when this promoted the node (its grant was then recomputed in ``conn``).
    """
    cfg = hello.get("cfg")
    if not hello.get("provisioned") or not isinstance(cfg, dict):
        return False
    row = conn.execute(
        """
        SELECT n.provisioning_state, n.registration_generation,
               ncs.generation_id AS config_generation,
               ncs.desired_config_version,
               ncs.last_applied_config_version
        FROM nodes n
        JOIN node_config_state ncs ON n.node_id = ncs.node_id
        WHERE n.node_id = ? AND n.removed_at IS NULL
        """,
        (node_id,),
    ).fetchone()
    if row is None or row["provisioning_state"] not in ("discovered", "onboarding"):
        return False
    generation, version = cfg.get("node_generation"), cfg.get("config_version")
    if generation is None or generation != row["registration_generation"] \
            or row["config_generation"] != generation:
        return False
    applied = row["last_applied_config_version"]
    if applied is not None and version <= applied:
        return False
    sent = conn.execute(
        """
        SELECT 1 FROM node_commands
        WHERE node_id = ? AND cmd_type = 'config' AND generation_id = ?
          AND config_version = ? AND last_sent_at IS NOT NULL
        """,
        (node_id, generation, version),
    ).fetchone()
    if sent is None:
        return False

    current = row["desired_config_version"] == version
    conn.execute(
        """
        UPDATE node_commands SET
            delivery_status = 'superseded', terminal_at = ?,
            failure_reason = 'confirmed_by_node', ack_deadline_at = NULL,
            next_attempt_at = NULL
        WHERE node_id = ? AND cmd_type = 'config' AND generation_id = ?
          AND config_version <= ? AND delivery_status IN ('pending', 'sent')
        """,
        (now_iso, node_id, generation, version),
    )
    conn.execute(
        """
        UPDATE node_config_state SET
            last_applied_config_version = ?,
            sync_status = CASE WHEN ? THEN 'in_sync' ELSE sync_status END,
            confirmation_source = 'traffic_observed',
            updated_at = ?
        WHERE node_id = ?
        """,
        (version, 1 if current else 0, now_iso, node_id),
    )
    log.info(
        "Node %s runs config v%s (generation %s, reported by its live session): "
        "confirmed without an applied ack", node_id, version, generation)
    if current:
        from ..flash.recovery import resolve_recovery
        resolve_recovery(conn, node_id, generation, now=now_iso)
    return try_finalize_onboarding(conn, node_id, now_iso)

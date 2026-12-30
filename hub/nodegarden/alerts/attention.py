"""Read-only evidence shared by the bell and the Hub assessment."""

import hashlib
import json
import sqlite3

from ..liveness.inventory import load_applied_measurement_expectations


def attention_revision(conn: sqlite3.Connection) -> str | None:
    """Match SQLite inputs across reads, independent of delivery and history.

    An equality token, never a verdict or a freshness clock. Both callers use
    the same WAL snapshot as their projection. Telemetry still requires a
    current, successful garden-health read.
    """
    digest = hashlib.sha256()
    try:
        for query in (
            """SELECT alert_event_id, alert_rule_id, node_id, generation_id,
                      measurement_id, severity, triggered_at, last_triggered_at,
                      trigger_value, unit_snapshot
               FROM alert_events WHERE lifecycle_status = 'open'
               ORDER BY alert_event_id""",
            """SELECT node_id, generation_id, measurement_id, alert_rule_id,
                      observed_at, breach_value, receipt_time, unit
               FROM threshold_evidence WHERE breach_value IS NOT NULL
               ORDER BY node_id, generation_id, measurement_id, alert_rule_id""",
            """SELECT alert_rule_id, name, measurement_id, operator, threshold_value,
                      threshold_min, threshold_max, severity, scope_type, scope_id
               FROM alert_rules WHERE enabled = 1 ORDER BY alert_rule_id""",
            """SELECT n.node_id, n.registration_generation, n.garden_id, n.system_id,
                      cfg.last_applied_config_version, rt.runtime_mode, rt.connectivity_status
               FROM nodes n
               LEFT JOIN node_config_state cfg ON cfg.node_id = n.node_id
                 AND cfg.generation_id = n.registration_generation
               LEFT JOIN node_runtime_state rt ON rt.node_id = n.node_id
                 AND rt.generation_id = n.registration_generation
               WHERE n.provisioning_state = 'provisioned' AND n.removed_at IS NULL
               ORDER BY n.node_id""",
        ):
            digest.update(json.dumps([tuple(row) for row in conn.execute(query)]).encode())
    except sqlite3.Error:
        return None
    return digest.hexdigest()


def verified_measurements(conn: sqlite3.Connection, items: list[dict]) -> dict:
    """Verify the surviving Journal bindings in one applied inventory read."""
    bound = [
        (item["context"]["node"]["entity_id"], item["alert_episode"])
        for item in items if item["alert_episode"]["binding"]
    ]
    if not bound:
        return {}
    try:
        applied = load_applied_measurement_expectations(conn, [node for node, _ in bound])
    except (sqlite3.Error, ValueError, TypeError):
        # A lost configuration is neither a lost episode nor proof of its target.
        return {}
    channels = {
        (item["node_id"], item["measurement_id"]): item
        for item in applied["expected_measurements"]
    }
    verified = {}
    for node, episode in bound:
        binding = episode["binding"]
        output = channels.get((node, binding["measurement_id"]))
        if (output and output["device_id"] == binding["device_id"]
                and output["unit"] == binding["unit"]):
            verified[episode["alert_event_id"]] = {
                "display_name": output["display_name"],
                "semantic_type": output["semantic_type"],
            }
    return verified

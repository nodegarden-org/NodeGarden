"""A bounded fact for suppressed breaches, separate from episode history."""

from collections import defaultdict
from datetime import datetime

from ..liveness.inventory import load_applied_measurement_expectations


def unresolved_by_node(conn, node_id=None):
    """Batch with current rules and open episodes on the same read snapshot."""
    result = defaultdict(dict)
    for row in conn.execute(
        """SELECT e.* FROM threshold_evidence e
           JOIN nodes n ON n.node_id = e.node_id
                       AND n.registration_generation = e.generation_id
           WHERE e.breach_value IS NOT NULL AND n.removed_at IS NULL
             AND (? IS NULL OR e.node_id = ?)""", (node_id, node_id),
    ):
        result[row["node_id"]][row["alert_rule_id"]] = row
    return result


def _outputs(conn, node_id):
    applied = load_applied_measurement_expectations(conn, [node_id])
    if not applied["node_coverage"][0]["applied_config_loaded"]:
        return None
    return {item["measurement_id"]: item["unit"] for item in applied["expected_measurements"]}


def reconcile_applied(conn, node_id):
    """Discard removed outputs on confirmed application, never on desired edits."""
    stored = conn.execute(
        "SELECT DISTINCT measurement_id FROM threshold_evidence WHERE node_id = ?",
        (node_id,),
    ).fetchall()
    if not stored:
        return
    outputs = _outputs(conn, node_id)
    if outputs is None:
        return
    conn.executemany(
        "DELETE FROM threshold_evidence WHERE node_id = ? AND measurement_id = ?",
        [(node_id, row[0]) for row in stored if row[0] not in outputs],
    )


def _previous(conn, key):
    return conn.execute(
        """SELECT observed_at, breach_value, receipt_time, unit FROM threshold_evidence
           WHERE node_id = ? AND generation_id = ? AND measurement_id = ?
             AND alert_rule_id = ?""", key,
    ).fetchone()


def _store(conn, key, stamp, value=None, receipt=False, unit=None):
    conn.execute(
        """INSERT INTO threshold_evidence
           (node_id, generation_id, measurement_id, alert_rule_id,
            observed_at, breach_value, receipt_time, unit)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(node_id, generation_id, measurement_id, alert_rule_id)
           DO UPDATE SET observed_at = excluded.observed_at,
                         breach_value = excluded.breach_value,
                         receipt_time = excluded.receipt_time, unit = excluded.unit""",
        (*key, stamp, value, int(receipt), unit),
    )


def _changed(key):
    return {"kind": "threshold_evidence_changed",
            "payload": {"node_id": key[0], "measurement_id": key[2]}}


def _superseded(previous, stamp, unit):
    if previous is None:
        return False
    if previous["breach_value"] is None and previous["unit"] != unit:
        return False
    now, prior = map(datetime.fromisoformat, (stamp, previous["observed_at"]))
    # A tie cannot establish recovery, irrespective of arrival order.
    return now < prior or (now == prior and previous["breach_value"] is not None)


def superseded(conn, key, stamp, unit):
    """A cooldown edit cannot let a replay displace a newer observed fact."""
    return _superseded(_previous(conn, key), stamp, unit)


def suppressed(conn, key, stamp, value, receipt, unit):
    previous = _previous(conn, key)
    if _superseded(previous, stamp, unit):
        return None
    if previous is None:
        outputs = _outputs(conn, key[0])
        if outputs is not None and key[2] not in outputs:
            return None
    _store(conn, key, stamp, value, receipt, unit)
    return _changed(key)


def confirmed_normal(conn, key, stamp, cooldown, unit):
    """A reliable normal can arrive before the delayed breach it supersedes."""
    previous = _previous(conn, key)
    if not previous and not cooldown:
        return None
    observed = datetime.fromisoformat(stamp)
    if previous and observed <= datetime.fromisoformat(previous["observed_at"]):
        return None
    if previous and previous["unit"] and unit != previous["unit"]:
        return None
    if previous and previous["breach_value"] is not None:
        _store(conn, key, stamp, unit=unit)
        return _changed(key)
    if not cooldown:
        return None

    # Retain only an ordering boundary. Stop advancing it after it covers
    # every timestamp which this episode's cooldown can still suppress.
    last = conn.execute(
        """SELECT last_triggered_at FROM alert_events
           WHERE node_id = ? AND generation_id = ? AND measurement_id = ?
             AND alert_rule_id = ? ORDER BY last_triggered_at DESC LIMIT 1""", key,
    ).fetchone()
    if last:
        origin = datetime.fromisoformat(last["last_triggered_at"])
        if observed > origin and (
            previous is None or
            (datetime.fromisoformat(previous["observed_at"]) - origin).total_seconds() < cooldown
        ):
            if previous is None:
                outputs = _outputs(conn, key[0])
                if outputs is not None and (
                    key[2] not in outputs or (unit and outputs[key[2]] and unit != outputs[key[2]])
                ):
                    return None
            _store(conn, key, stamp, unit=unit)
    return None

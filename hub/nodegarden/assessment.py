"""O01 action assessment. Read-only, independent of trust and delivery."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime
from typing import Iterable, Literal

from pydantic import BaseModel, ConfigDict

from .alerts.evaluator import evaluate_threshold
from .alerts.lifecycle import scope_matches
from .liveness.inventory import TelemetryUnavailableError

_SEVERITY_ORDER = ("critical", "error", "warning", "info")


class LivingAssessment(BaseModel):
    model_config = ConfigDict(frozen=True)
    status: Literal["green", "amber", "red", "neutral"]
    reason: str
    message: str
    node_id: str | None = None
    measurement_id: str | None = None
    data_gap: str | None = None
    open_alert_count: int = 0


def check_context(node, context):
    """Reject a mixed read if monitoring changed while awaiting telemetry."""
    if not context or any(
        node[k] != context["node_state"][k]
        for k in ("registration_generation", "last_applied_config_version",
                  "runtime_mode", "garden_id", "system_id")
    ):
        raise TelemetryUnavailableError("Monitoring changed during assessment")


def open_episodes(conn, node_id=None):
    """Complete current-generation source, independent of the history cursor."""
    rows = conn.execute(
        """
        SELECT ae.*, n.name AS node_name,
               COALESCE(ar.name, ae.rule_name_snapshot) AS rule_name
        FROM alert_events ae
        JOIN nodes n ON ae.node_id = n.node_id
        LEFT JOIN alert_rules ar ON ae.alert_rule_id = ar.alert_rule_id
        WHERE ae.lifecycle_status = 'open'
          AND n.provisioning_state = 'provisioned' AND n.removed_at IS NULL
          AND ae.generation_id = n.registration_generation
          AND (? IS NULL OR n.node_id = ?)
        ORDER BY ae.triggered_at DESC, ae.alert_event_id DESC
        """, (node_id, node_id),
    )
    by_node = defaultdict(list)
    for row in rows:
        by_node[row["node_id"]].append(row)
    return by_node


def enabled_limits(conn):
    by_measurement = defaultdict(list)
    for rule in conn.execute(
        "SELECT * FROM alert_rules WHERE enabled = 1 ORDER BY alert_rule_id"
    ):
        by_measurement[rule["measurement_id"]].append(rule)
    return by_measurement


def _priority(fact):
    # Action leads. Required uncertainty blocks green. Empty groups and
    # valid readings without limits can neither prove nor veto green.
    if fact.status in ("red", "amber"):
        return (5 if fact.status == "red" else 4,
                fact.reason == "open_alert", fact.reason == "threshold")
    if fact.reason in ("empty", "no_limits"):
        return (1, fact.reason == "no_limits")
    if fact.status == "green":
        return (2,)
    return (3, fact.reason != "waiting")


def aggregate(children: Iterable[LivingAssessment]) -> LivingAssessment:
    """Reduce facts, preserving the difference between optional and unknown."""
    facts = list(children)
    if not facts:
        return LivingAssessment(
            status="neutral", reason="empty", message="No measurements expected."
        )
    winner = max(facts, key=_priority)
    gap = winner.data_gap or next((f.data_gap for f in facts if f.data_gap), None)
    return winner.model_copy(update={
        "open_alert_count": sum(f.open_alert_count for f in facts),
        "data_gap": gap,
    })


def reading_state(item, episodes):
    """A queued receipt can outrank a later physical breach in Influx LAST."""
    if item["state"] != "ok" or not episodes:
        return item["state"]
    latest = item.get("latest") or {}
    for episode in episodes:
        if episode["trigger_value"] is None or episode["trigger_value"] == latest.get("value"):
            continue
        # Legacy points have no time provenance. A conflicting value at
        # the same physical instant also cannot supersede a known breach.
        if latest.get("unconfirmed_time") or not latest.get("time"):
            return "unknown"
        if datetime.fromisoformat(latest["time"]) <= datetime.fromisoformat(episode["last_triggered_at"]):
            return "unknown"
    return item["state"]


def _reading(item, rules, open_rules) -> LivingAssessment:
    node_id, mid = item["node_id"], item["measurement_id"]

    def result(status, reason, text, *, gap=False):
        message = f"{item.get('display_name') or mid} · {text}"
        return LivingAssessment(
            status=status, reason=reason, node_id=node_id, measurement_id=mid,
            message=message, data_gap=message if gap else None,
        )

    if item["state"] == "failed":
        return result("amber", "failed", "Reading failed.", gap=True)
    if item["state"] == "stale":
        if item["has_reported"] or item.get("first_reading") == "overdue":
            return result("amber", "overdue", "Reading overdue.", gap=True)
        if item.get("first_reading") == "waiting" and not open_rules:
            return result("neutral", "waiting", "Waiting for the first reading.")
    if item["state"] != "ok" or not item["has_reported"]:
        return result("neutral", "unknown", "Reading status unknown.", gap=True)

    latest = item.get("latest") or {}
    value = latest.get("value")
    if (not item.get("semantically_assessable") or latest.get("uncalibrated")
            or latest.get("unscaled") or not isinstance(value, (int, float))
            or not math.isfinite(value)):
        return result("neutral", "uninterpreted", "No interpreted value.", gap=True)

    # An open episode already carries the evaluated condition and frozen
    # severity. Other limits still matter, including during cooldown.
    applicable = [
        rule for rule in rules
        if rule["severity"] != "info" and rule["alert_rule_id"] not in open_rules
    ]
    if not applicable:
        return result("neutral", "no_limits", "No applicable limits.")
    violations = [
        rule for rule in applicable if evaluate_threshold(value, rule)
    ]
    if violations:
        rule = max(violations, key=lambda r: r["severity"] == "critical")
        status = "red" if rule["severity"] == "critical" else "amber"
        return result(status, "threshold", f"Limit breached · {rule['name']}")
    return result("green", "within_limits", "Within configured limits.")


def _episode_fact(episodes, rules, display_name=None):
    if not episodes:
        return None
    actionable = [e for e in episodes if e["severity"] in ("warning", "error", "critical")]
    # Changing the condition closes its episode. A severity edit keeps the
    # proven breach, even across a gap. Only its current action can increase,
    # never the historical severity, delivery or count of actionable OPENs.
    first = episodes[0]  # Highest frozen severity.
    open_ids = {e["alert_rule_id"] for e in episodes}
    strongest = min(
        (r for r in rules if r["alert_rule_id"] in open_ids),
        key=lambda r: _SEVERITY_ORDER.index(r["severity"]), default=None,
    )
    if (strongest and _SEVERITY_ORDER.index(strongest["severity"])
            < _SEVERITY_ORDER.index(first["severity"])):
        mid = first["measurement_id"]
        return LivingAssessment(
            status="red" if strongest["severity"] == "critical" else "amber",
            reason="threshold", message=f"{display_name or mid} · Limit breached · {strongest['name']}",
            node_id=first["node_id"], measurement_id=mid, open_alert_count=len(actionable),
        )
    if not actionable:
        return None
    return LivingAssessment(
        status="red" if first["severity"] == "critical" else "amber",
        reason="open_alert", message=f"Open alert · {first['title']}",
        node_id=first["node_id"], measurement_id=first["measurement_id"],
        open_alert_count=len(actionable),
    )


def _suppressed_fact(item, rules, open_ids, evidence):
    """A later receipt is neither recovery nor a new freshness anchor."""
    if not evidence:
        return None, None
    latest = item.get("latest") or {}
    value = latest.get("value")
    confirmed = (item["state"] == "ok" and item.get("semantically_assessable")
                 and not latest.get("unconfirmed_time") and latest.get("time")
                 and not latest.get("uncalibrated") and not latest.get("unscaled")
                 and isinstance(value, (int, float)) and math.isfinite(value))
    latest_at = datetime.fromisoformat(latest["time"]) if confirmed else None
    candidates = []
    for rule in rules:
        rid = rule["alert_rule_id"]
        row = evidence.get(rid)
        if (not row or rid in open_ids or rule["severity"] == "info"
                or row["measurement_id"] != item["measurement_id"]
                or not evaluate_threshold(row["breach_value"], rule)):
            continue
        observed = datetime.fromisoformat(row["observed_at"])
        # A lengthened cooldown can cover samples beyond the saved ordering
        # boundary. A newer confirmed normal in LAST wins on this read.
        if (latest_at and observed < latest_at <= item["evaluated_at"]
                and row["unit"] == latest.get("unit") and not evaluate_threshold(value, rule)):
            continue
        threshold = item.get("threshold_seconds")
        current = bool(item.get("semantically_assessable") and threshold is not None
                       and 0 <= (item["evaluated_at"] - observed).total_seconds() <= threshold)
        candidates.append((current, rule["severity"] == "critical", observed, rid, row, rule))
    if not candidates:
        return None, None

    current, critical, observed, _, row, rule = max(candidates)
    gap = any(not candidate[0] for candidate in candidates)
    if (not gap and not row["receipt_time"] and latest_at == observed
            and value == row["breach_value"]):
        # LAST already proves the same breach and _reading evaluates it.
        return None, None

    mid = item["measurement_id"]
    name = item.get("display_name") or mid
    unresolved = f"{name} · Recovery unconfirmed."
    message = f"{name} · Limit breached · {rule['name']}" if current else unresolved
    fact = LivingAssessment(
        status=("red" if critical else "amber") if current else "neutral",
        reason="threshold" if current else "unknown", message=message,
        node_id=item["node_id"], measurement_id=mid, data_gap=unresolved if gap else None,
    )
    return fact, {
        "value": row["breach_value"], "unit": row["unit"], "timestamp": observed,
        "receipt_time": bool(row["receipt_time"]), "current": current,
    }


def assess_node(node, items, known, episodes, limits, evidence):
    """Return one node verdict and its per-output evidence from the same read."""
    node_id = node["node_id"]
    by_measurement = defaultdict(list)
    for event in episodes:
        if event["generation_id"] == node["registration_generation"]:
            by_measurement[event["measurement_id"]].append(event)
    for events in by_measurement.values():
        events.sort(key=lambda e: _SEVERITY_ORDER.index(e["severity"]))

    readings = {}
    conflicts = {}
    facts = []
    if not known:
        message = "Expected readings unknown."
        facts.append(LivingAssessment(
            status="neutral", reason="unknown", message=message,
            node_id=node_id, data_gap=message,
        ))
        # Loss of coverage does not prove that a channel was removed.
        for mid, events in by_measurement.items():
            if alarm := _episode_fact(events, limits.get(mid, ())):
                facts.append(alarm)
    else:
        for item in items:
            mid = item["measurement_id"]
            events = by_measurement[mid]
            state = reading_state(item, events)
            if state != item["state"]:
                item = dict(item, state=state)
            rules = [r for r in limits.get(mid, ()) if scope_matches(r, node_id, node)]
            open_ids = {e["alert_rule_id"] for e in events}
            reading = _reading(item, rules, open_ids)
            alarm = _episode_fact(events, rules, item.get("display_name"))
            breach, conflict = _suppressed_fact(item, rules, open_ids, evidence)
            sources = [f for f in (alarm, breach, reading) if f is not None]
            # A weaker or older fact must not replace a leading open trigger.
            # Keep stale evidence when it prevents an unsupported all-clear.
            if conflict and (max(sources, key=_priority) is breach or (
                not alarm and reading.reason != "threshold"
            )):
                conflicts[mid] = conflict
            readings[mid] = aggregate(sources)
            facts.append(readings[mid])

        contact = node["connectivity_status"] or "unknown"
        if items and contact != "online":
            late = contact in ("stale", "offline") and any(
                i["has_reported"] or i.get("first_reading") == "overdue" for i in items
            )
            message = f"{node['name'] or node_id} · Contact {contact}."
            if late or contact == "unknown":
                facts.append(LivingAssessment(
                    status="amber" if late else "neutral", reason=contact,
                    node_id=node_id, message=message, data_gap=message,
                ))
    living = aggregate(facts)
    if living.status == "green":
        living = LivingAssessment(
            status="green", reason="within_limits",
            message="Assessed readings are within limits.",
        )
    return living, readings, by_measurement, conflicts

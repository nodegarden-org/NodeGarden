"""Garden health legacy rollup plus Overview health/completeness axes.

The top-level ``status`` and every existing nested ``status`` retain the
Phase-1 semantics: open alerts plus persisted node connectivity. The additive
Overview axes use the complete applied-config measurement inventory instead.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException

from .deps import get_calibration_sessions, get_db, get_influxdb
from ..alerts.attention import attention_revision
from ..alerts.evidence import unresolved_by_node
from ..assessment import aggregate, assess_node, check_context, enabled_limits, open_episodes
from ..db.influxdb import InfluxDBClient
from ..db.sqlite import SQLiteManager
from ..liveness.inventory import (
    TelemetryUnavailableError,
    build_expected_measurement_inventory,
)
from ..node_detail.registration import registration_id


GREEN, YELLOW, RED = "green", "yellow", "red"
_RANK = {GREEN: 0, YELLOW: 1, RED: 2}
_YELLOW_CONNECTIVITY = {"stale", "offline", "unknown"}
_MEASUREMENT_STATES = ("ok", "stale", "failed", "unknown")
_CONNECTIVITY_STATES = ("online", "stale", "offline", "unknown")

_COMPLETENESS_RANK = {
    "garden_no_contact": 7,
    "system_no_contact": 6,
    "offline_node": 5,
    "measurement_failed": 4,
    "measurement_never_reported": 3,
    "stale": 2,
    "unknown": 1,
}

_PUBLIC_REASON_FIELDS = (
    "type",
    "message",
    "garden_id",
    "garden_name",
    "system_id",
    "system_name",
    "node_id",
    "node_name",
    "measurement_id",
    "state",
    "connectivity_status",
    "severity",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _worst(statuses) -> str:
    """Legacy worst-of rollup. Empty remains green by contract."""
    worst = GREEN
    for status in statuses:
        if _RANK[status] > _RANK[worst]:
            worst = status
    return worst


def _node_status(connectivity: str, counts: dict) -> tuple[str, list]:
    """Compute the unchanged legacy node status and connectivity reasons."""
    reasons: list = []
    status = GREEN

    if counts.get("critical", 0) > 0:
        status = RED
    elif counts.get("warning", 0) > 0 or counts.get("error", 0) > 0:
        status = YELLOW

    if connectivity in _YELLOW_CONNECTIVITY:
        if _RANK[YELLOW] > _RANK[status]:
            status = YELLOW
        reasons.append({
            "type": "connectivity",
            "connectivity_status": connectivity,
            "message": f"Node is {connectivity}",
        })

    return status, reasons


def _finding(
    finding_type: str,
    message: str,
    *,
    rank: int,
    node: dict | None = None,
    garden: dict | None = None,
    system: dict | None = None,
    measurement_id: str | None = None,
    state: str | None = None,
    connectivity_status: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    event_id: str = "",
) -> dict:
    if node is not None:
        garden = node.get("_garden") or garden
        system = node.get("_system") or system
    if garden is None and system is not None:
        garden = system.get("_garden")
    return {
        "type": finding_type,
        "message": message,
        "rank": rank,
        "status": status,
        "garden_id": garden.get("garden_id") if garden else None,
        "garden_name": garden.get("name") if garden else None,
        "system_id": system.get("system_id") if system else None,
        "system_name": system.get("name") if system else None,
        "node_id": node.get("node_id") if node else None,
        "node_name": node.get("name") if node else None,
        "measurement_id": measurement_id,
        "state": state,
        "connectivity_status": connectivity_status,
        "severity": severity,
        "_garden_order": garden.get("display_order", 2**31) if garden else 2**31,
        "_garden_created": garden.get("created_at", "") if garden else "",
        "_garden_id": garden.get("garden_id", "") if garden else "",
        "_system_name": system.get("name", "\uffff") if system else "\uffff",
        "_system_id": system.get("system_id", "") if system else "",
        "_event_id": event_id,
    }


def _finding_key(finding: dict) -> tuple:
    return (
        -finding["rank"],
        finding["_garden_order"],
        finding["_garden_created"],
        finding["_system_name"],
        finding.get("node_id") or "",
        finding.get("measurement_id") or "",
        finding["_garden_id"],
        finding["_system_id"],
        finding["_event_id"],
    )


def _public_reason(finding: dict | None) -> dict | None:
    if finding is None:
        return None
    return {field: finding.get(field) for field in _PUBLIC_REASON_FIELDS}


def _health_axis(
    nodes: list[dict],
    inventory_items: list[dict],
    alert_findings: list[dict],
) -> dict:
    node_ids = {node["node_id"] for node in nodes}
    scope_inventory = [
        item for item in inventory_items if item["node_id"] in node_ids
    ]
    # Semantic assessability, not mere reporting. An uncalibrated pH probe or
    # an unscaled soil sensor is producing hardware evidence, but nothing in
    # that evidence says the water is healthy — counting it would paint the
    # axis GREEN on the strength of an ADC count. With no assessable
    # measurement the axis correctly reports "unavailable" (status None).
    assessable_count = sum(
        item["state"] == "ok" and item.get("semantically_assessable", True)
        for item in scope_inventory
    )
    scope_findings = [
        finding
        for finding in alert_findings
        if finding.get("node_id") in node_ids
    ]
    alert_counts = {
        "critical": sum(
            finding.get("status") == RED for finding in scope_findings
        ),
        "warning_or_error": sum(
            finding.get("status") == YELLOW for finding in scope_findings
        ),
    }
    if assessable_count == 0:
        return {
            "status": None,
            "primary_reason": None,
            "alert_counts": alert_counts,
        }

    if not scope_findings:
        return {
            "status": GREEN,
            "primary_reason": None,
            "alert_counts": alert_counts,
        }

    winner = min(scope_findings, key=_finding_key)
    return {
        "status": winner["status"],
        "primary_reason": _public_reason(winner),
        "alert_counts": alert_counts,
    }


def _last_contact_at(nodes: list[dict]) -> str | None:
    """Return the latest Hub receive time in a provisioned-node scope."""
    timestamps = [
        node["last_seen_at"] for node in nodes if node.get("last_seen_at")
    ]
    return max(timestamps) if timestamps else None


def _silent_system_finding(systems: list[dict], nodes: list[dict]) -> dict | None:
    silent = []
    for system in systems:
        system_nodes = [
            node for node in nodes if node.get("system_id") == system["system_id"]
        ]
        if system_nodes and all(
            node["connectivity_status"] == "offline" for node in system_nodes
        ):
            silent.append(system)
    if not silent:
        return None

    silent.sort(
        key=lambda system: (
            system["_garden"]["display_order"],
            system["_garden"]["created_at"],
            system["name"],
            system["system_id"],
        )
    )
    first = silent[0]
    source_node = None
    if len(silent) == 1:
        first_nodes = [
            node for node in nodes
            if node.get("system_id") == first["system_id"]
        ]
        if len(first_nodes) == 1:
            source_node = first_nodes[0]
    remaining = len(silent) - 1
    message = f"{first['name']} system isn't checking in."
    if remaining:
        message = (
            f"{first['name']} system and {remaining} more "
            f"{'system' if remaining == 1 else 'systems'} aren't checking in."
        )
    return _finding(
        "system_no_contact",
        message,
        rank=_COMPLETENESS_RANK["system_no_contact"],
        node=source_node,
        garden=first["_garden"],
        system=first,
        connectivity_status="offline",
    )


def _completeness_findings(
    nodes: list[dict],
    systems: list[dict],
    inventory_items: list[dict],
    node_coverage: list[dict],
    *,
    scope_garden: dict | None = None,
    scope_gardens: list[dict] | None = None,
) -> list[dict]:
    node_ids = {node["node_id"] for node in nodes}
    scope_inventory = [
        item for item in inventory_items if item["node_id"] in node_ids
    ]
    inventory_by_node: dict[str, list[dict]] = {}
    for item in scope_inventory:
        inventory_by_node.setdefault(item["node_id"], []).append(item)
    coverage_by_node = {
        fact["node_id"]: fact
        for fact in node_coverage
        if fact["node_id"] in node_ids
    }

    findings: list[dict] = []

    gardens_to_check = scope_gardens
    if gardens_to_check is None:
        gardens_to_check = [scope_garden] if scope_garden is not None else []
    for garden in gardens_to_check:
        garden_nodes = [
            node for node in nodes if node["garden_id"] == garden["garden_id"]
        ]
        if garden_nodes and all(
            node["connectivity_status"] == "offline" for node in garden_nodes
        ):
            source_node = garden_nodes[0] if len(garden_nodes) == 1 else None
            finding = _finding(
                "garden_no_contact",
                f"{garden['name']} has no node contact",
                rank=_COMPLETENESS_RANK["garden_no_contact"],
                garden=garden,
                connectivity_status="offline",
            )
            if source_node is not None:
                finding["node_id"] = source_node["node_id"]
                finding["node_name"] = source_node["name"]
            findings.append(finding)

    system_finding = _silent_system_finding(systems, nodes)
    if system_finding is not None:
        findings.append(system_finding)

    for node in nodes:
        connectivity = node["connectivity_status"]
        coverage = coverage_by_node.get(node["node_id"])
        if coverage is not None and not coverage["applied_config_loaded"]:
            node_label = node["name"] or node["node_id"]
            findings.append(_finding(
                "unknown",
                "NodeGarden can't determine the expected readings for "
                f"{node_label}.",
                rank=_COMPLETENESS_RANK["unknown"],
                node=node,
                state="unknown",
            ))
        if connectivity == "offline" and inventory_by_node.get(node["node_id"]):
            findings.append(_finding(
                "offline_node",
                f"{node['name'] or node['node_id']} is offline",
                rank=_COMPLETENESS_RANK["offline_node"],
                node=node,
                connectivity_status=connectivity,
            ))
        elif connectivity == "stale":
            findings.append(_finding(
                "node_stale",
                f"{node['name'] or node['node_id']} is stale",
                rank=_COMPLETENESS_RANK["stale"],
                node=node,
                connectivity_status=connectivity,
            ))
        elif connectivity == "unknown":
            findings.append(_finding(
                "node_unknown",
                f"{node['name'] or node['node_id']} connectivity is unknown",
                rank=_COMPLETENESS_RANK["unknown"],
                node=node,
                connectivity_status=connectivity,
            ))

        for item in inventory_by_node.get(node["node_id"], []):
            state = item["state"]
            measurement_id = item["measurement_id"]
            if state == "failed":
                findings.append(_finding(
                    "measurement_failed",
                    f"{measurement_id} failed",
                    rank=_COMPLETENESS_RANK["measurement_failed"],
                    node=node,
                    measurement_id=measurement_id,
                    state=state,
                ))
            if not item["has_reported"]:
                findings.append(_finding(
                    "measurement_never_reported",
                    f"{measurement_id} has never reported",
                    rank=_COMPLETENESS_RANK["measurement_never_reported"],
                    node=node,
                    measurement_id=measurement_id,
                    state=state,
                ))
            if state == "stale":
                findings.append(_finding(
                    "measurement_stale",
                    f"{measurement_id} is stale",
                    rank=_COMPLETENESS_RANK["stale"],
                    node=node,
                    measurement_id=measurement_id,
                    state=state,
                ))
            elif state == "unknown":
                findings.append(_finding(
                    "measurement_unknown",
                    f"{measurement_id} state is unknown",
                    rank=_COMPLETENESS_RANK["unknown"],
                    node=node,
                    measurement_id=measurement_id,
                    state=state,
                ))

    if not scope_inventory and not findings:
        scope_system = systems[0] if len(systems) == 1 else None
        scope_node = nodes[0] if len(nodes) == 1 else None
        findings.append(_finding(
            "unknown",
            "No expected measurements are available",
            rank=_COMPLETENESS_RANK["unknown"],
            node=scope_node,
            garden=scope_garden,
            system=scope_system,
            state="unknown",
        ))

    return findings


def _completeness_axis(
    nodes: list[dict],
    systems: list[dict],
    inventory_items: list[dict],
    node_coverage: list[dict],
    *,
    scope_garden: dict | None = None,
    scope_gardens: list[dict] | None = None,
) -> dict:
    node_ids = {node["node_id"] for node in nodes}
    scope_inventory = [
        item for item in inventory_items if item["node_id"] in node_ids
    ]
    measurement_counts = {state: 0 for state in _MEASUREMENT_STATES}
    for item in scope_inventory:
        measurement_counts[item["state"]] += 1

    connectivity_counts = {state: 0 for state in _CONNECTIVITY_STATES}
    for node in nodes:
        connectivity_counts[node["connectivity_status"]] += 1

    unknown_node_ids = {
        fact["node_id"]
        for fact in node_coverage
        if fact["node_id"] in node_ids
        and (
            not fact["applied_revision_present"]
            or not fact["applied_config_loaded"]
        )
    }

    assessable_count = measurement_counts["ok"]

    findings = _completeness_findings(
        nodes,
        systems,
        scope_inventory,
        node_coverage,
        scope_garden=scope_garden,
        scope_gardens=scope_gardens,
    )
    winner = min(findings, key=_finding_key) if findings else None
    has_expected_basis = bool(nodes) and bool(scope_inventory)
    is_complete = has_expected_basis and winner is None
    return {
        "is_complete": is_complete,
        "has_assessable_measurements": assessable_count > 0,
        "expected_measurement_count": len(scope_inventory),
        "assessable_measurement_count": assessable_count,
        "never_reported_count": sum(
            not item["has_reported"] for item in scope_inventory
        ),
        "unknown_node_coverage_count": len(unknown_node_ids),
        "measurement_state_counts": measurement_counts,
        "connectivity_counts": connectivity_counts,
        "primary_reason": _public_reason(winner),
    }


def compute_garden_health(
    conn,
    inventory_items: list[dict] | None = None,
    node_coverage: list[dict] | None = None,
    *,
    contexts: dict | None = None,
) -> dict:
    """Build the unchanged legacy tree and additive Overview axes."""
    inventory_items = inventory_items or []
    node_coverage = node_coverage or []

    garden_rows = conn.execute(
        "SELECT garden_id, name, display_order, created_at "
        "FROM gardens ORDER BY display_order ASC, created_at ASC, garden_id ASC"
    ).fetchall()
    gardens: dict[str, dict] = {}
    for row in garden_rows:
        garden = {
            "garden_id": row["garden_id"],
            "name": row["name"],
            "display_order": row["display_order"],
            "created_at": row["created_at"],
            "status": GREEN,
            "systems": {},
            "unassigned_nodes": [],
            "_nodes": [],
            "_node_statuses": [],
        }
        gardens[garden["garden_id"]] = garden

    system_rows = conn.execute(
        "SELECT system_id, garden_id, name, created_at FROM systems "
        "ORDER BY name ASC, created_at ASC, system_id ASC"
    ).fetchall()
    systems_by_id: dict[str, dict] = {}
    for row in system_rows:
        garden = gardens.get(row["garden_id"])
        if garden is None:
            continue
        system = {
            "system_id": row["system_id"],
            "name": row["name"],
            "status": GREEN,
            "nodes": [],
            "_nodes": [],
            "_node_statuses": [],
            "_garden": garden,
        }
        garden["systems"][system["system_id"]] = system
        systems_by_id[system["system_id"]] = system

    node_rows = conn.execute(
        """
        SELECT n.node_id, n.name, n.garden_id, n.system_id, n.registration_generation,
               nrs.last_seen_at, nrs.runtime_mode, ncs.last_applied_config_version,
               COALESCE(nrs.connectivity_status, 'unknown') AS connectivity_status
        FROM nodes n
        LEFT JOIN node_runtime_state nrs ON n.node_id = nrs.node_id
          AND nrs.generation_id = n.registration_generation
        LEFT JOIN node_config_state ncs ON ncs.node_id = n.node_id
          AND ncs.generation_id = n.registration_generation
        WHERE n.provisioning_state = 'provisioned' AND n.removed_at IS NULL
        ORDER BY n.node_id ASC
        """
    ).fetchall()

    # check_context below checks each surviving registration. A removed
    # registration has no row left to check after the telemetry round trip.
    if contexts is not None and contexts.keys() != {row["node_id"] for row in node_rows}:
        raise TelemetryUnavailableError("Monitoring changed during assessment")

    alerts_by_node = open_episodes(conn)
    limits = enabled_limits(conn)
    evidence = unresolved_by_node(conn)
    expected = defaultdict(list)
    for item in inventory_items:
        expected[item["node_id"]].append(item)
    known_nodes = {
        c["node_id"] for c in node_coverage
        if c["applied_config_loaded"] and c["applied_revision_present"]
    }
    living_by_node = {}

    inventory_by_key = {
        (item["node_id"], item["measurement_id"]): item
        for item in inventory_items
    }
    alert_findings: list[dict] = []
    all_nodes: list[dict] = []

    for row in node_rows:
        node_id = row["node_id"]
        if contexts is not None:
            check_context(row, contexts.get(node_id))
        living_by_node[node_id], _, _, _ = assess_node(
            row, expected[node_id], node_id in known_nodes, alerts_by_node[node_id], limits,
            evidence[node_id],
        )
        garden = gardens.get(row["garden_id"])
        if garden is None:
            continue
        system = systems_by_id.get(row["system_id"])
        node_meta = {
            "node_id": row["node_id"],
            "name": row["name"],
            "garden_id": row["garden_id"],
            "system_id": row["system_id"],
            "last_seen_at": row["last_seen_at"],
            "connectivity_status": row["connectivity_status"],
            "_garden": garden,
            "_system": system,
        }
        all_nodes.append(node_meta)
        garden["_nodes"].append(node_meta)
        if system is not None:
            system["_nodes"].append(node_meta)

        counts = {"critical": 0, "error": 0, "warning": 0, "info": 0}
        legacy_alert_reasons = []
        for alert in alerts_by_node.get(row["node_id"], []):
            severity = alert["severity"]
            if severity in counts:
                counts[severity] += 1
            legacy_alert_reasons.append({
                "type": "alert",
                "severity": severity,
                "measurement_id": alert["measurement_id"],
                "message": alert["title"],
            })

            inventory_item = inventory_by_key.get(
                (row["node_id"], alert["measurement_id"])
            )
            if inventory_item is None or inventory_item["state"] != "ok":
                continue
            # An episode on a measurement that is no longer semantically
            # interpretable cannot drive Garden Health.
            if not inventory_item.get("semantically_assessable", True):
                continue
            if severity == "critical":
                status, rank = RED, _RANK[RED]
            elif severity in {"warning", "error"}:
                status, rank = YELLOW, _RANK[YELLOW]
            else:
                continue
            alert_findings.append(_finding(
                "alert",
                alert["title"],
                rank=rank,
                node=node_meta,
                measurement_id=alert["measurement_id"],
                state="ok",
                severity=severity,
                status=status,
                event_id=alert["alert_event_id"],
            ))

        legacy_status, connectivity_reasons = _node_status(
            row["connectivity_status"], counts
        )
        node_obj = {
            "living": living_by_node[node_id].model_dump(),
            "node_id": row["node_id"],
            "registration_id": registration_id(row["registration_generation"]),
            "name": row["name"],
            "status": legacy_status,
            "connectivity_status": row["connectivity_status"],
            "open_alert_counts": counts,
            "reasons": legacy_alert_reasons + connectivity_reasons,
        }
        if system is not None:
            system["nodes"].append(node_obj)
            system["_node_statuses"].append(legacy_status)
        else:
            garden["unassigned_nodes"].append(node_obj)
        garden["_node_statuses"].append(legacy_status)

    def living(nodes):
        return aggregate(living_by_node[n["node_id"]] for n in nodes).model_dump()

    gardens_out = []
    global_legacy_statuses = []
    all_systems = list(systems_by_id.values())
    global_health = _health_axis(all_nodes, inventory_items, alert_findings)
    global_completeness = _completeness_axis(
        all_nodes,
        all_systems,
        inventory_items,
        node_coverage,
        scope_gardens=list(gardens.values()),
    )
    for garden in gardens.values():
        systems_out = []
        garden_systems = list(garden["systems"].values())
        for system in garden_systems:
            system["living"] = living(system["_nodes"])
            system["status"] = _worst(system["_node_statuses"])
            system["last_contact_at"] = _last_contact_at(system["_nodes"])
            system["health"] = _health_axis(
                system["_nodes"], inventory_items, alert_findings
            )
            system["completeness"] = _completeness_axis(
                system["_nodes"], [system], inventory_items, node_coverage
            )
            systems_out.append(system)

        garden["living"] = living(garden["_nodes"])
        garden["status"] = _worst(garden["_node_statuses"])
        garden["last_contact_at"] = _last_contact_at(garden["_nodes"])
        garden["health"] = _health_axis(
            garden["_nodes"], inventory_items, alert_findings
        )
        garden["completeness"] = _completeness_axis(
            garden["_nodes"], garden_systems, inventory_items, node_coverage,
            scope_garden=garden,
        )
        for system in garden_systems:
            for private_key in ("_nodes", "_node_statuses", "_garden"):
                del system[private_key]
        garden["systems"] = systems_out
        for private_key in ("_nodes", "_node_statuses"):
            del garden[private_key]
        gardens_out.append(garden)
        global_legacy_statuses.append(garden["status"])

    return {
        "generated_at": _now_iso(),
        "status": _worst(global_legacy_statuses),
        "living": living(all_nodes),
        "health": global_health,
        "completeness": global_completeness,
        "gardens": gardens_out,
    }


router = APIRouter(tags=["garden-health"])


@router.get("/api/garden-health")
def get_garden_health(
    db: SQLiteManager = Depends(get_db),
    influxdb: InfluxDBClient = Depends(get_influxdb),
    calibration_sessions=Depends(get_calibration_sessions),
):
    """Return legacy combined status plus additive Overview axes."""
    conn = db.get_connection()
    try:
        inventory = build_expected_measurement_inventory(
            conn, influxdb, calibration_sessions
        )
        # Influx I/O has finished. Bind the verdict and the bell's equality
        # token to the same SQLite facts without blocking concurrent writers.
        with db.snapshot() as snapshot:
            result = compute_garden_health(
                snapshot, inventory["items"], inventory["node_coverage"],
                contexts=inventory.get("contexts"),
            )
            result["attention_revision"] = attention_revision(snapshot)
            return result
    except TelemetryUnavailableError:
        raise HTTPException(
            503,
            detail={
                "error": "telemetry_unavailable",
                "message": "Telemetry storage is temporarily unavailable. "
                "Hub state and commands are still operational.",
            },
        )

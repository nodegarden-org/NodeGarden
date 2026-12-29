"""Batched composition of the Frozen Alpha Fleet operator read model."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Iterable, Mapping

from ..liveness.inventory import (
    TelemetryUnavailableError,
    build_expected_measurement_inventory,
)
from ..ota.firmware_store import FirmwareManifestError
from ..runtime.schedule import derive_expected_contact_schedule
from .models import (
    ExpectedContact,
    FleetCounts,
    FleetEvidence,
    FleetIdentity,
    FleetItem,
    FleetPlacement,
    FleetReason,
    FleetResponse,
    OperatorVerdict,
    SetupProjection,
    TechnicalContext,
)


REASON_DEFINITIONS = {
    "safe_mode": ("error", True, 1, "Safe mode",
                  "Running with limited operation until it is cleared.", "node-info"),
    "no_contact": (
        "error", True, 2, "No contact",
        "Has not checked in — reporting schedule unknown", "node-info",
    ),
    "all_measurements_failed": (
        "error", True, 3, "All readings failed",
        "No expected reading could be obtained.", "readings",
    ),
    "config_rejected": (
        "error", True, 4, "Config rejected",
        "The Node refused the last configuration it was sent.", "config",
    ),
    "contact_stale": (
        "warning", True, 5, "Contact stale",
        "Expected contact has not arrived.", "node-info",
    ),
    "applied_coverage_unknown": (
        "warning", True, 6, "Expected readings unknown",
        "NodeGarden cannot determine what this Node should be reporting.", "config",
    ),
    "expected_measurements_unavailable": (
        "warning", True, 7, "Expected readings unavailable",
        "Expected readings are not currently available.", "readings",
    ),
    "assessment_unavailable": (
        "warning", True, 8, "Assessment unavailable",
        "NodeGarden cannot assess this Node's readings right now.", "readings",
    ),
    "connectivity_unknown": (
        "info", False, 9, "Connectivity unknown",
        "NodeGarden cannot currently tell whether this Node is reachable.",
        "node-info",
    ),
    "awaiting_first_readings": (
        "info", False, 10, "Awaiting first readings",
        "Set up — waiting for the first reading.", "readings",
    ),
    "firmware_unknown": (
        "info", False, 11, "Firmware unknown",
        "NodeGarden does not know which firmware this Node is running.",
        "node-info",
    ),
    "firmware_outdated": (
        "info", False, 12, "Firmware outdated",
        "Running firmware differs from the Hub artifact.", "node-info",
    ),
}

SEVERITY_BAND = {"error": 0, "warning": 1, "info": 2}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def make_reason(code: str, *, detail: str | None = None,
                count: int | None = None) -> FleetReason:
    severity, _attention, _rank, title, default_detail, evidence_tab = (
        REASON_DEFINITIONS[code]
    )
    return FleetReason(
        code=code,
        severity=severity,
        title=title,
        detail=detail if detail is not None else default_detail,
        count=count,
        evidence_tab=evidence_tab,
    )


def reason_needs_attention(code: str) -> bool:
    return bool(REASON_DEFINITIONS[code][1])


def order_reasons(
    reasons: Iterable[FleetReason], *, connectivity_status: str
) -> list[FleetReason]:
    unique = {reason.code: reason for reason in reasons}

    def key(reason: FleetReason):
        rank = REASON_DEFINITIONS[reason.code][2]
        if connectivity_status == "offline" and reason.code == "no_contact":
            rank = 0
        return SEVERITY_BAND[reason.severity], rank, reason.code

    return sorted(unique.values(), key=key)


def compose_operator(
    reasons: Iterable[FleetReason], *, connectivity_status: str
) -> OperatorVerdict:
    ordered = order_reasons(reasons, connectivity_status=connectivity_status)
    return OperatorVerdict(
        needs_attention=any(reason_needs_attention(reason.code) for reason in ordered),
        primary_reason=ordered[0] if ordered else None,
        secondary_reasons=ordered[1:],
    )


def project_setup(
    provisioning_state: str,
    sync_status: str,
    placement_scope: str,
) -> SetupProjection:
    if provisioning_state == "discovered":
        values = ("discovered", "info", "Discovered", "Ready to begin setup.")
    elif sync_status == "rejected":
        values = (
            "config_rejected", "warning", "Config rejected",
            "The Node refused the configuration it was sent.",
        )
    elif sync_status == "pending_ack":
        values = (
            "config_awaiting_confirmation", "info", "Awaiting confirmation",
            "The Node is applying its configuration.",
        )
    elif sync_status == "pending_delivery":
        values = (
            "config_sending", "info", "Sending config",
            "The configuration is waiting to be delivered.",
        )
    elif sync_status == "in_sync":
        detail = (
            "Choose a garden to finish setup."
            if placement_scope == "unplaced"
            else "Placement is ready; finish setup to make this Node operational."
        )
        values = ("awaiting_placement", "info", "Awaiting placement", detail)
    else:
        values = (
            "awaiting_configuration", "info", "Awaiting configuration",
            "Choose and send this Node's configuration.",
        )
    return SetupProjection(stage=values[0], severity=values[1],
                           title=values[2], detail=values[3])


def project_placement(node: Mapping[str, object]) -> FleetPlacement:
    garden_id = node.get("garden_id")
    system_id = node.get("system_id")
    scope = "system" if system_id else ("garden_wide" if garden_id else "unplaced")
    return FleetPlacement(
        scope=scope,
        garden_id=garden_id,
        garden_name=node.get("garden_name") if garden_id else None,
        system_id=system_id,
        system_name=node.get("system_name") if system_id else None,
    )


def measurement_reasons(items: list[Mapping[str, object]], coverage: Mapping[str, object] | None) -> list[FleetReason]:
    coverage_known = bool(
        coverage
        and coverage.get("applied_revision_status") == "known"
        and coverage.get("applied_config_loaded")
    )
    if not coverage_known:
        return [make_reason("applied_coverage_unknown")]

    expected_count = len(items)
    failed_count = sum(item.get("state") == "failed" for item in items)
    if expected_count > 0 and failed_count == expected_count:
        return [make_reason("all_measurements_failed")]

    unavailable_count = sum(
        item.get("state") == "failed"
        or (item.get("state") == "stale" and (
            bool(item.get("has_reported")) or item.get("first_reading") == "overdue"
        ))
        for item in items
    )
    if unavailable_count:
        return [make_reason(
            "expected_measurements_unavailable",
            count=unavailable_count,
            detail=f"{unavailable_count} expected readings are not currently available.",
        )]

    if any(not bool(item.get("has_reported")) for item in items):
        return [make_reason("awaiting_first_readings")]
    return []


def firmware_reasons(node: Mapping[str, object], manifest: Mapping[str, object] | None) -> list[FleetReason]:
    if manifest is None:
        return []
    running_version = node.get("fw_version")
    running_hash = node.get("fw_build_hash")
    if not running_version:
        return [make_reason("firmware_unknown")]

    artifact_version = manifest.get("version")
    artifact_hash = manifest.get("build_hash")
    differs = (
        artifact_version is not None and running_version != artifact_version
    ) or (
        running_hash is not None
        and artifact_hash is not None
        and running_hash != artifact_hash
    )
    if not differs:
        return []

    running = str(running_version)
    artifact = str(artifact_version or "unknown")
    if running_hash and artifact_hash and running_version == artifact_version:
        running = f"{running} ({running_hash})"
        artifact = f"{artifact} ({artifact_hash})"
    return [make_reason(
        "firmware_outdated",
        detail=f"Running {running} · Hub artifact {artifact}.",
    )]


def connectivity_reasons(status: str, sleep_schedule: str) -> list[FleetReason]:
    if status == "online":
        return []
    if status == "stale":
        return [make_reason("contact_stale")]
    if status == "offline":
        detail = (
            "Expected continuous connection"
            if sleep_schedule == "not_expected"
            else "Has not checked in — reporting schedule unknown"
        )
        return [make_reason("no_contact", detail=detail)]
    return [make_reason("connectivity_unknown")]


def _load_nodes(conn) -> list[dict]:
    rows = conn.execute(
        """
        SELECT
            n.node_id, n.name, n.garden_id, n.system_id,
            n.provisioning_state, n.registration_generation,
            n.board_identity_source,
            CASE WHEN n.board_identity_source IN ('reported','manual')
                 THEN bp.board_profile_id END AS confirmed_profile_id,
            g.name AS garden_name, s.name AS system_name,
            bp.display_name AS board_display_name,
            nrs.last_seen_at, nrs.connectivity_status, nrs.power_policy,
            nrs.battery_percent, nrs.runtime_mode, nrs.sleep_phase,
            nrs.fw_version, nrs.fw_build_hash,
            ncs.sync_status
        FROM nodes n
        LEFT JOIN gardens g ON g.garden_id = n.garden_id
        LEFT JOIN systems s ON s.system_id = n.system_id
        LEFT JOIN board_profiles bp
          ON bp.board_profile_id = n.board_profile_id
        LEFT JOIN node_runtime_state nrs
          ON nrs.node_id = n.node_id
         AND nrs.generation_id = n.registration_generation
        LEFT JOIN node_config_state ncs
          ON ncs.node_id = n.node_id
         AND ncs.generation_id = n.registration_generation
        WHERE n.removed_at IS NULL
        ORDER BY n.node_id
        """
    ).fetchall()
    return [dict(row) for row in rows]


def _artifact_manifest(firmware_store) -> Mapping[str, object] | None:
    strict_reader = getattr(firmware_store, "get_manifest_strict", None)
    if callable(strict_reader):
        manifest = strict_reader()
        artifact_present = manifest is not None
    else:
        manifest = firmware_store.get_manifest()
        has_firmware = getattr(firmware_store, "has_firmware", None)
        artifact_present = (
            bool(has_firmware()) if callable(has_firmware) else None
        )
    if manifest is None and artifact_present is not True:
        return None
    if not isinstance(manifest, Mapping):
        raise FirmwareManifestError("Firmware manifest cannot be read")
    if artifact_present is False:
        return None
    for field in ("version", "build_hash"):
        value = manifest.get(field)
        if not isinstance(value, str) or not value:
            raise FirmwareManifestError(
                f"Firmware manifest has invalid {field}"
            )
    return manifest


def build_fleet_response(
    conn,
    influxdb,
    calibration_sessions,
    firmware_store,
    *,
    attention: bool = False,
    generated_at: datetime | None = None,
) -> FleetResponse:
    generated_at = generated_at or utc_now()
    nodes = _load_nodes(conn)
    operational_ids = [
        node["node_id"] for node in nodes
        if node["provisioning_state"] == "provisioned"
    ]

    measurements_available = True
    inventory = {"items": [], "node_coverage": []}
    expected_counts: dict[str, int] = {}
    try:
        inventory = build_expected_measurement_inventory(
            conn,
            influxdb,
            calibration_sessions,
            node_ids=operational_ids,
            now=generated_at,
        )
    except TelemetryUnavailableError as exc:
        measurements_available = False
        inventory["node_coverage"] = exc.node_coverage
        expected_counts = exc.expected_counts

    inventory_by_node: dict[str, list[dict]] = defaultdict(list)
    for item in inventory["items"]:
        inventory_by_node[item["node_id"]].append(item)
    coverage_by_node = {
        fact["node_id"]: fact for fact in inventory["node_coverage"]
    }

    manifest = _artifact_manifest(firmware_store)
    items: list[FleetItem] = []
    for node in nodes:
        state = node["provisioning_state"]
        if state not in ("discovered", "onboarding", "provisioned"):
            raise ValueError(f"Unknown active provisioning state: {state}")

        placement = project_placement(node)
        schedule = derive_expected_contact_schedule(
            power_policy=node.get("power_policy"),
            runtime_mode=node.get("runtime_mode"),
            sleep_phase=node.get("sleep_phase"),
            periodic_scheduler_supported=False,
        )
        section = "operational" if state == "provisioned" else "setup"
        connectivity_status = (
            node.get("connectivity_status") or "unknown"
            if section == "operational"
            else None
        )
        technical_context = TechnicalContext(
            power_policy=node.get("power_policy"),
            battery_percent=node.get("battery_percent"),
            fw_version=node.get("fw_version"),
            last_contact_at=node.get("last_seen_at"),
            connectivity_status=connectivity_status,
            expected_contact=ExpectedContact(
                sleep_schedule=schedule.sleep_schedule,
                sleep_phase=schedule.sleep_phase,
            ),
        )
        display_name = node.get("name") or None
        identity = FleetIdentity(
            display_name=display_name,
            board_profile_id=node["confirmed_profile_id"],
            board_identity_source=node["board_identity_source"],
            fallback_label=f"Node {node['node_id']}",
            hardware_label=(
                node.get("board_display_name") if section == "setup" else None
            ),
        )

        if section == "setup":
            item = FleetItem(
                node_id=node["node_id"],
                section=section,
                identity=identity,
                placement=placement,
                technical_context=technical_context,
                setup=project_setup(
                    state, node.get("sync_status") or "unknown", placement.scope
                ),
                operator=None,
            )
        else:
            reasons = connectivity_reasons(
                connectivity_status, schedule.sleep_schedule
            )
            if node.get("runtime_mode") == "safe_mode":
                reasons.append(make_reason("safe_mode"))
            if node.get("sync_status") == "rejected":
                reasons.append(make_reason("config_rejected"))
            if measurements_available:
                reasons.extend(measurement_reasons(
                    inventory_by_node.get(node["node_id"], []),
                    coverage_by_node.get(node["node_id"]),
                ))
            else:
                coverage = coverage_by_node.get(node["node_id"])
                coverage_known = bool(
                    coverage
                    and coverage.get("applied_revision_status") == "known"
                    and coverage.get("applied_config_loaded")
                )
                if not coverage_known:
                    reasons.append(make_reason("applied_coverage_unknown"))
                elif expected_counts.get(node["node_id"], 0) > 0:
                    reasons.append(make_reason("assessment_unavailable"))
            reasons.extend(firmware_reasons(node, manifest))
            item = FleetItem(
                node_id=node["node_id"],
                section=section,
                identity=identity,
                placement=placement,
                technical_context=technical_context,
                setup=None,
                operator=compose_operator(
                    reasons, connectivity_status=connectivity_status
                ),
            )
        items.append(item)

    def sort_key(item: FleetItem):
        name = item.identity.display_name
        return (
            0 if item.section == "setup" else 1,
            1 if name is None else 0,
            name.casefold() if name is not None else "",
            item.node_id,
        )

    items.sort(key=sort_key)
    all_items = items
    setup_count = sum(item.section == "setup" for item in all_items)
    operational_count = sum(item.section == "operational" for item in all_items)
    needs_attention_count = sum(
        item.section == "operational"
        and item.operator is not None
        and item.operator.needs_attention
        for item in all_items
    )
    if attention:
        items = [
            item for item in all_items
            if item.section == "operational"
            and item.operator is not None
            and item.operator.needs_attention
        ]

    return FleetResponse(
        generated_at=generated_at,
        evidence=FleetEvidence(
            measurements=("available" if measurements_available else "unavailable"),
            firmware_artifact=("present" if manifest is not None else "absent"),
        ),
        counts=FleetCounts(
            setup=setup_count,
            operational=operational_count,
            needs_attention=needs_attention_count,
        ),
        items=items,
    )

"""Discovery handler — MQTT hardware_info → upsert node + runtime state."""

import json, logging, re
from datetime import datetime, timezone
from ..db.sqlite import SQLiteManager
from ..alerts.lifecycle import (
    NODE_GENERATION_CHANGED,
    close_open_episodes_for_node_generation,
    emit_episode_closures,
)
from ..flash.recovery import (
    CONTINUITY_REASSOCIATION,
    is_recovery_announcement,
    open_recovery_generation,
    run_recovery,
)
from ..lifecycle import new_generation_id
from ..ingestion.sqlite_writer import update_runtime_state_with_changes
from ..ota.session import recompute_grant
from ..ws.events import (
    emit_config_sync_changed,
    emit_node_discovered,
    emit_node_runtime_changed,
    emit_node_updated,
)

log = logging.getLogger(__name__)

def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def resolve_reported_board_identity(conn, node_id, payload):
    """Resolve the board identity a node declares in hardware_info.

    Board identity is a flash-time declaration: the id written to NVS at flash
    time and reported back verbatim. The hub trusts a reported id it knows, and
    records identity as unknown otherwise. It never infers the carrier board
    from chip_model, flash/psram size, or attached-hardware hints — those facts
    describe capabilities, not which board the chip is soldered to.

    Returns (board_profile_id, board_identity_source). The id is None whenever
    the source is 'unknown'; there is no placeholder profile.
    """
    raw = payload.get("board_profile_id")
    if not isinstance(raw, str) or not raw.strip():
        return None, "unknown"

    reported = raw.strip()
    known = conn.execute(
        "SELECT 1 FROM board_profiles WHERE board_profile_id = ?", (reported,)
    ).fetchone()
    if known is None:
        log.warning(
            "Node %s reported board_profile_id %r, which this hub does not "
            "know — recording board identity as unknown (no fallback board "
            "was assigned)", node_id, reported)
        return None, "unknown"

    return reported, "reported"


class DiscoveryHandler:
    def __init__(self, db: SQLiteManager, ws_manager=None, ota_sessions=None):
        self._db = db
        self._ws = ws_manager
        # OTA F1-B: a registration change recomputes the node's grant in the
        # changing transaction; the stored grant then goes to the live
        # session (§5.2 invariants). The discovery insert gets its authority
        # row from a migration-019 trigger in the same transaction.
        self._ota_sessions = ota_sessions

    def _publish_grant(self, node_id):
        if self._ota_sessions is not None:
            self._ota_sessions.publish_live_grant(node_id)

    def handle_message(self, client, userdata, message):
        try:
            self._process(message.topic, message.payload)
        except Exception:
            log.exception("Discovery error (topic=%s)", message.topic)

    def _process(self, topic, raw):
        parts = topic.split("/")
        if len(parts) != 4 or parts[1] != "unprovisioned" or parts[3] != "hardware_info":
            return
        if not raw or raw == b"":
            return
        try:
            p = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        if not isinstance(p, dict):
            return

        discovery_id = p.get("discovery_id")
        if "discovery_id" in p and (
            not isinstance(discovery_id, str) or not re.fullmatch(r"[0-9a-f]{16}", discovery_id)
        ):
            return

        node_id = parts[2]
        now = _now()
        # camera_module / microsd describe attached hardware, not board
        # identity. They gate capabilities only.
        has_camera = bool(p.get("camera_module", False))
        has_microsd = p.get("microsd") not in (None, False, 0)

        conn = self._db.get_connection()
        existing = conn.execute("SELECT * FROM nodes WHERE node_id = ?", (node_id,)).fetchone()
        unchanged = False
        if existing and discovery_id:
            try:
                previous = json.loads(existing["discovered_hardware_json"] or "{}")
            except ValueError:
                previous = None
            if isinstance(previous, dict) and previous.get("discovery_id") == discovery_id:
                # A delayed refresh, including one retained by the broker,
                # cannot undo removal or start a reinstall after setup.
                if existing["removed_at"] is not None or is_recovery_announcement(existing):
                    return
                # Preserve runtime updates, e.g. a new IP on reconnect. The
                # same scan needs neither a metadata rewrite nor a UI event.
                unchanged = previous == p
            elif conn.execute(
                """SELECT 1 FROM node_lifecycle_history
                   WHERE node_id = ? AND CASE WHEN json_valid(hardware_json)
                   THEN json_extract(hardware_json, '$.discovery_id') END = ?
                   LIMIT 1""", (node_id, discovery_id),
            ).fetchone():
                # Also reject a replay from an earlier registration. Consult
                # the history only on a boot change, never on every refresh.
                return
        board_id, board_source = resolve_reported_board_identity(conn, node_id, p)
        generation_id = (
            existing["registration_generation"]
            if existing and existing["removed_at"] is None
            else new_generation_id()
        )
        reassociated = bool(existing and existing["removed_at"] is not None)
        closures = []

        # A node the hub records as provisioned cannot be announcing itself on
        # the unprovisioned namespace unless its config store was erased —
        # provisioned firmware clears this retained topic and stops publishing
        # to it. That is the reinstall boundary, and it is a repair, not a
        # reassociation: identity and history stay with the node.
        recovering = (
            existing is not None
            and not reassociated
            and is_recovery_announcement(existing)
        )

        if recovering:
            failure = None
            with self._db.transaction() as txn:
                txn.execute("SAVEPOINT reinstall")
                try:
                    generation_id = open_recovery_generation(
                        txn, existing, p,
                        board_profile_id=board_id,
                        board_identity_source=board_source,
                        now=now,
                    )
                    run_recovery(
                        txn, node_id, generation_id,
                        existing["registration_generation"], now=now,
                    )
                    recompute_grant(txn, node_id)
                except Exception as exc:
                    # Roll back the entire replay. The erase is still a fact:
                    # revoke sync before releasing the writer lock to late ACKs.
                    txn.execute("ROLLBACK TO reinstall")
                    state = txn.execute(
                        """UPDATE node_config_state SET sync_status='unknown', updated_at=?
                           WHERE node_id=? AND generation_id=?
                           RETURNING sync_status, confirmation_source,
                               desired_config_version AS desired_version,
                               last_sent_config_version AS sent_version,
                               last_applied_config_version AS applied_version,
                               last_rejected_config_version AS rejected_version,
                               NULL AS reject_reason""",
                        (now, node_id, existing["registration_generation"]),
                    ).fetchone()
                    failure = exc
            if failure is not None:
                if self._ws and state:
                    emit_config_sync_changed(self._ws, node_id, dict(state))
                raise failure
            self._publish_grant(node_id)
            if self._ws:
                emit_node_updated(
                    self._ws,
                    {"node_id": node_id, "event": "firmware_reinstalled"},
                )
        elif existing and not reassociated and not unchanged:
            # Re-announcement within the same generation. A valid reported id
            # upgrades identity (legacy firmware -> reflashed firmware), but a
            # payload that omits it must not demote what the node already told
            # us, and must never overwrite a manual selection.
            identity_sql, identity_params = "", ()
            if board_source == "reported":
                identity_sql = ", board_profile_id=?, board_identity_source='reported'"
                identity_params = (board_id,)
            conn.execute(f"""UPDATE nodes SET chip_model=?, psram_size=?, flash_size=?,
                has_camera=?, has_microsd=?, discovered_hardware_json=?, updated_at=?
                {identity_sql}
                WHERE node_id=? AND removed_at IS NULL""",
                (p.get("chip_model"), p.get("psram_size"), p.get("flash_size"),
                 int(has_camera), int(has_microsd), json.dumps(p), now)
                + identity_params + (node_id,))
            if self._ws:
                emit_node_updated(self._ws, {"node_id": node_id, "event": "rediscovery"})
        elif not existing:
            with self._db.transaction() as txn:
                txn.execute("""INSERT INTO nodes (node_id, board_profile_id,
                board_identity_source, provisioning_state,
                has_camera, has_microsd, chip_model, psram_size, flash_size,
                discovered_hardware_json, discovered_at, created_at, updated_at,
                registration_generation, generation_required)
                VALUES (?,?,?,'discovered',?,?,?,?,?,?,?,?,?,?,1)""",
                (node_id, board_id, board_source, int(has_camera), int(has_microsd),
                 p.get("chip_model"), p.get("psram_size"), p.get("flash_size"),
                 json.dumps(p), now, now, now, generation_id))
                txn.execute("""INSERT INTO node_runtime_state (
                    node_id, connectivity_status, created_at, updated_at, generation_id
                    ) VALUES (?, 'online', ?, ?, ?)""", (node_id, now, now, generation_id))
                txn.execute("""INSERT INTO node_config_state (
                    node_id, sync_status, created_at, updated_at, generation_id)
                    VALUES (?,'unknown',?,?,?)""", (node_id, now, now, generation_id))
            if self._ws:
                emit_node_discovered(self._ws, {"node_id": node_id, "has_camera": has_camera})
            log.info("Node %s discovered", node_id)
        elif reassociated:
            # A hardware_info message on the explicitly unprovisioned channel
            # is the only reassociation boundary. Historical rows retain G1;
            # all active state starts empty under G2.
            with self._db.transaction() as txn:
                closures = close_open_episodes_for_node_generation(
                    txn,
                    node_id,
                    existing["registration_generation"],
                    NODE_GENERATION_CHANGED,
                    resolved_at=now,
                )
                ordinal = txn.execute(
                    "SELECT COALESCE(MAX(generation_number), 0) + 1 "
                    "FROM node_lifecycle_history WHERE node_id = ?", (node_id,)
                ).fetchone()[0]
                # Reassociation is an explicit identity reset: the previous
                # generation's board is no longer evidence about this one, so
                # identity comes from this payload alone.
                txn.execute("""UPDATE nodes SET name=NULL, garden_id=NULL, system_id=NULL,
                    board_profile_id=?, board_identity_source=?,
                    provisioning_state='discovered', chip_model=?,
                    psram_size=?, flash_size=?, has_camera=?, has_microsd=?,
                    microsd_capacity=NULL, discovered_hardware_json=?, discovered_at=?,
                    provisioned_at=NULL, updated_at=?, registration_generation=?,
                    generation_required=1, removed_at=NULL WHERE node_id=?""",
                    (board_id, board_source, p.get("chip_model"), p.get("psram_size"),
                     p.get("flash_size"), int(has_camera), int(has_microsd),
                     json.dumps(p), now, now, generation_id, node_id))
                txn.execute("""INSERT INTO node_runtime_state (
                    node_id, connectivity_status, created_at, updated_at, generation_id)
                    VALUES (?, 'online', ?, ?, ?)""", (node_id, now, now, generation_id))
                txn.execute("""INSERT INTO node_config_state (
                    node_id, sync_status, created_at, updated_at, generation_id)
                    VALUES (?, 'unknown', ?, ?, ?)""", (node_id, now, now, generation_id))
                # Explicitly a reassociation: this generation starts a new
                # logical node, so history does not follow it across the
                # boundary. See migration 015.
                txn.execute("""INSERT INTO node_lifecycle_history (
                    generation_id, node_id, generation_number, board_profile_id,
                    hardware_json, discovered_at, created_at, continuity)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (generation_id, node_id, ordinal, board_id, json.dumps(p),
                     now, now, CONTINUITY_REASSOCIATION))
                recompute_grant(txn, node_id)
            self._publish_grant(node_id)
            if self._ws:
                emit_episode_closures(self._ws, closures)
                emit_node_discovered(
                    self._ws, {"node_id": node_id, "has_camera": has_camera}
                )
            log.info("Node %s reassociated as generation %s", node_id, generation_id)

        runtime_update = update_runtime_state_with_changes(
            conn, node_id, p, now, generation_id
        )
        if (existing and not reassociated and not recovering and self._ws
                and runtime_update.runtime_event_changes):
            emit_node_runtime_changed(
                self._ws, node_id, runtime_update.runtime_event_changes
            )

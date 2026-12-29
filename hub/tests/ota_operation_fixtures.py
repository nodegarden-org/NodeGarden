"""Shared fixtures for the OTA operation tests (H3-B1).

The OTA gate is closed in production (``'ota'`` is not a supported command
and no node reports OTA capability). These helpers open it only through the
explicit ``OPEN_GATE`` argument, never by touching module state, so a test
that forgets to pass it proves the production refusal instead.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from nodegarden.commands.service import iso
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.ota import operations as ops
from nodegarden.ota.operations import ArtifactBinding, OtaGate

NOW = "2026-10-30T10:00:00Z"
SHA_A = "a" * 64
SHA_B = "b" * 64
TARGET_VERSION = "0.2.0"
TARGET_BUILD = "abc1234"
OLD_VERSION = "0.1.0"
OLD_BUILD = "old1234"
ARTIFACT = ArtifactBinding(SHA_A, 1000, TARGET_VERSION, TARGET_BUILD)
ARTIFACT_B = ArtifactBinding(SHA_B, 2000, "0.3.0", "def5678")
OPEN_GATE = OtaGate(lambda: True, lambda conn, node: True)

BOOT_OLD = "boot-1"
BOOT_NEW = "boot-2"


def at(seconds: int, base: str = NOW) -> str:
    start = datetime.strptime(base, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc)
    return iso(start + timedelta(seconds=seconds))


def database(tmp_path, name: str = "ota.db") -> SQLiteManager:
    path = str(tmp_path / name)
    run_migrations(path)
    run_seed(path)
    return SQLiteManager(path)


def add_node(db, node_id: str = "n1", *, board: str | None = "bp_devkit30",
             power: str | None = "wired", fw=(OLD_VERSION, OLD_BUILD),
             provisioning: str = "provisioned") -> str:
    """A provisioned node with a runtime row. Returns its generation."""
    conn = db.get_connection()
    conn.execute(
        "INSERT OR IGNORE INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (NOW, NOW))
    conn.execute(
        """INSERT INTO nodes (node_id, name, garden_id, board_profile_id,
               provisioning_state, provisioned_at, discovered_at, created_at,
               updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (node_id, f"Node {node_id}",
         "g1" if provisioning == "provisioned" else None, board, provisioning,
         NOW if provisioning == "provisioned" else None, NOW, NOW, NOW))
    conn.execute(
        """INSERT INTO node_runtime_state (node_id, last_seen_at,
               connectivity_status, power_policy, fw_version, fw_build_hash,
               created_at, updated_at)
           VALUES (?, ?, 'online', ?, ?, ?, ?, ?)""",
        (node_id, NOW, power, fw[0], fw[1], NOW, NOW))
    return generation(db, node_id)


def generation(db, node_id: str = "n1") -> str:
    return db.get_connection().execute(
        "SELECT registration_generation FROM nodes WHERE node_id = ?",
        (node_id,)).fetchone()[0]


def create(db, node_id: str = "n1", *, artifact=ARTIFACT, now=NOW, **kwargs):
    kwargs.setdefault("gate", OPEN_GATE)
    return ops.create_operation(db, node_id=node_id, artifact=artifact,
                                now=now, **kwargs)


def op(db, operation_id: str) -> dict:
    return ops.get_operation(db.get_connection(), operation_id)


def transport(db, operation_id: str):
    return db.get_connection().execute(
        "SELECT nc.* FROM node_commands nc JOIN ota_operations o "
        "ON o.command_id = nc.command_id WHERE o.operation_id = ?",
        (operation_id,)).fetchone()


def event(db, operation_id: str, name: str, detail=None, *, now=None,
          generation_id: str | None = None):
    row = op(db, operation_id)
    return ops.record_node_event(
        db, node_id=row["node_id"], command_id=row["command_id"],
        node_generation=generation_id or row["node_generation"], event=name,
        detail=detail, now=now or at(60))


def confirmed_detail(boot=BOOT_NEW, version=TARGET_VERSION,
                     build=TARGET_BUILD, img_state="valid"):
    return {"boot_id": boot, "fw_version": version, "fw_build_hash": build,
            "img_state": img_state}


def seconds_since(observed_at: str, base: str = NOW) -> int:
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    return int((datetime.strptime(observed_at, fmt)
                - datetime.strptime(base, fmt)).total_seconds())


def health(db, operation_id: str, observed_at: str, *, boot=BOOT_NEW,
           version=TARGET_VERSION, build=TARGET_BUILD, uptime=None,
           generation_id=None):
    """One synthetic health observation (no firmware sends these yet).

    The node's uptime defaults to the seconds since NOW, so successive
    observations are distinct and a repeated one is a replay.
    """
    row = op(db, operation_id)
    return ops.record_health_observation(
        db, node_id=row["node_id"],
        node_generation=generation_id or row["node_generation"],
        boot_id=boot, fw_version=version, fw_build_hash=build,
        uptime_s=seconds_since(observed_at) if uptime is None else uptime,
        observed_at=observed_at)


def drive(db, state: str, node_id: str = "n1") -> str:
    """Create an operation and bring it into ``state`` along a legal path.

    Every step is real service or product SQL — no state is written by hand —
    so each state carries exactly the evidence the schema demands of it.
    Timeline: created at NOW, dispatched +10 s, accepted +20 s, installed
    +30 s, confirmed +40 s, healthy +101 s and +102 s (both after the 60 s
    health minimum, distinct uptimes).
    """
    oid = create(db, node_id).operation["operation_id"]
    if state == "queued":
        return oid
    if state == "expired":
        ops.reconcile_deadlines(db, now=at(24 * 3600))
        return oid
    if state == "cancelled":
        db.get_connection().execute(
            """UPDATE node_commands SET delivery_status = 'failed',
                   failure_reason = 'firmware_not_supported', terminal_at = ?
               WHERE command_id = ?""", (at(5), op(db, oid)["command_id"]))
        return oid
    assert ops.mark_dispatch_attempt(db, oid, now=at(10))
    if state == "dispatched":
        return oid
    if state == "unknown":
        ops.reconcile_deadlines(db, now=at(24 * 3600))
        return oid
    if state == "abandoned":
        db.get_connection().execute(
            "UPDATE nodes SET registration_generation = ? WHERE node_id = ?",
            (f"gen_replaced_{node_id}", node_id))
        return oid
    if state == "declined":
        event(db, oid, "rejected", {"reason": "battery_low"}, now=at(20))
        return oid
    event(db, oid, "accepted", now=at(20))
    if state == "downloading":
        return oid
    if state == "failed":
        event(db, oid, "failed", {"reason": "checksum_mismatch"}, now=at(30))
        return oid
    event(db, oid, "installed", {"boot_id": BOOT_OLD}, now=at(30))
    if state == "installed":
        return oid
    if state == "rolled_back":
        event(db, oid, "rolled_back", {"boot_id": BOOT_NEW}, now=at(40))
        return oid
    event(db, oid, "confirmed", confirmed_detail(), now=at(40))
    if state == "verifying":
        return oid
    health(db, oid, at(101))
    health(db, oid, at(102))
    assert op(db, oid)["state"] == "succeeded"
    return oid

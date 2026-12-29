"""
Seed reference data into SQLite.

Hub settings are inserted on first boot and skipped on subsequent starts.
Board profiles are reference hardware data and are re-synced from the
canonical catalog on every start, so corrected pin truth reaches installs
that have already booted. This module does NOT handle broker credentials —
see credentials.py.
"""

import json
import logging
import sqlite3
from datetime import datetime, timezone

from ..boards.catalog import BOARD_PROFILES, as_map
from ..boards.model import project_pin_map

log = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Board Profiles ─────────────────────────────────────────────
#
# The canonical board data lives in nodegarden.boards.catalog, which is the
# single authority for pin truth: labels, capabilities, ADC banks, restrictions,
# rails and resource preference. Nothing here restates it — this module only
# writes it to SQLite.

# ── Hub Settings ───────────────────────────────────────────────
#
# Defaults from api_endpoints.md (Hub Settings section).
# Settings are seeded, not user-created. Users can change values
# but not create or delete settings.

HUB_SETTINGS = [
    ("retention_days_raw", 90,
     "InfluxDB raw data retention in days"),
    ("retention_days_downsampled", 365,
     "InfluxDB downsampled data retention in days"),
    ("timelapse_fps", 24,
     "Frames per second for timelapse rendering"),
    ("timelapse_resolution", "1280x720",
     "Output resolution for timelapse rendering"),
    ("snapshot_retention_days", 90,
     "Days to keep camera snapshots before pruning"),
    ("timelapse_retention_days", 365,
     "Days to keep rendered timelapses before pruning (MP4s are small; "
     "this is mainly for tidiness, not space)"),
    ("ntp_sync_interval_wired", 21600,
     "NTP re-sync interval for wired nodes (seconds)"),
    ("ntp_sync_interval_battery", 86400,
     "NTP re-sync interval for battery nodes (seconds)"),
    ("offline_grace_seconds", 120,
     "Grace period after expected interval before marking node offline"),
    ("multiplier", 2,
     "Expected reporting intervals allowed before a node is stale"),
    ("calibration_timeout_seconds", 300,
     "Hub-side timeout warning if probe doesn't stabilize during calibration"),
    ("global_notifications_enabled", True,
     "Master switch for all notification delivery"),
]


def seed_board_profiles(conn: sqlite3.Connection) -> None:
    """Write the canonical board profiles, refreshing them on every startup.

    Board profiles are reference data describing physical hardware, not user
    data: nothing outside this seed ever writes the table. So the canonical
    catalog wins outright rather than being skipped when a row already exists
    — otherwise an install that booted once would keep a pin map we have since
    established is electrically wrong, and no amount of correcting the catalog
    would ever reach it.

    created_at is preserved on update; everything else is derived from
    nodegarden.boards.catalog.
    """
    now = _now_iso()
    for bp in BOARD_PROFILES:
        pin_map = as_map(bp["pins"])
        conn.execute(
            """
            INSERT INTO board_profiles (
                board_profile_id, firmware_target, profile_key, display_name,
                reference_layout, pin_map_json, i2c_sda_pin, i2c_scl_pin,
                power_rails_json, preferred_resources_json,
                standard_planning_json, power_defaults_json,
                deep_sleep_current_ua,
                has_camera, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(board_profile_id) DO UPDATE SET
                firmware_target = excluded.firmware_target,
                profile_key = excluded.profile_key,
                display_name = excluded.display_name,
                reference_layout = excluded.reference_layout,
                pin_map_json = excluded.pin_map_json,
                i2c_sda_pin = excluded.i2c_sda_pin,
                i2c_scl_pin = excluded.i2c_scl_pin,
                power_rails_json = excluded.power_rails_json,
                preferred_resources_json = excluded.preferred_resources_json,
                standard_planning_json = excluded.standard_planning_json,
                power_defaults_json = excluded.power_defaults_json,
                deep_sleep_current_ua = excluded.deep_sleep_current_ua,
                has_camera = excluded.has_camera
            """,
            (
                bp["board_profile_id"],
                bp["firmware_target"],
                bp["profile_key"],
                bp["display_name"],
                bp["reference_layout"],
                json.dumps(project_pin_map(pin_map)),
                bp["i2c_sda_pin"],
                bp["i2c_scl_pin"],
                json.dumps(bp["power_rails"]),
                json.dumps(bp["preferred_resources"]),
                json.dumps(bp["standard_planning"]),
                json.dumps(bp["power_defaults"]),
                bp["deep_sleep_current_ua"],
                bp["has_camera"],
                now,
            ),
        )

    log.info("Board profiles synced (%d canonical profile(s))",
             len(BOARD_PROFILES))


def seed_hub_settings(conn: sqlite3.Connection) -> None:
    """Insert hub settings defaults, skipping any that already exist."""
    now = _now_iso()
    inserted = 0
    for key, value, description in HUB_SETTINGS:
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO hub_settings (
                setting_key, value_json, description,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (key, json.dumps(value), description, now, now),
        )
        if cursor.rowcount > 0:
            inserted += 1

    if inserted:
        log.info("Seeded %d hub setting(s)", inserted)
    else:
        log.info("Hub settings already present — skipped")


def run_seed(db_path: str) -> None:
    """Seed all reference data. Idempotent."""
    conn = sqlite3.connect(db_path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")

    conn.execute("BEGIN")
    try:
        seed_board_profiles(conn)
        seed_hub_settings(conn)
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()

"""Synthetic profiles and insert-only rows for the Hub liveness tests."""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from nodegarden.commands.service import iso


@dataclass(frozen=True)
class NodeSpec:
    node_id: str
    metrics_profile: str
    power_policy: str = "wired"
    has_camera: bool = False
    lag_minutes: int = 5


NODES = (
    NodeSpec("demo_reservoir", "reservoir"),
    NodeSpec("demo_doser", "doser"),
    NodeSpec("demo_reservoir_backup", "reservoir_backup", lag_minutes=95),
    NodeSpec("demo_climate", "climate"),
    NodeSpec("demo_air_aux", "air_aux"),
    NodeSpec("demo_bed_west", "bed_west", power_policy="battery", lag_minutes=64),
    NodeSpec("demo_bed_west_aux", "bed_aux", power_policy="battery"),
    NodeSpec("demo_bed_west_probe", "bed_probe"),
    NodeSpec("demo_bed_west_backup", "bed_backup", lag_minutes=480),
    NodeSpec("demo_camera_canopy", "camera", has_camera=True),
    NodeSpec("demo_herb_east", "herb", power_policy="battery"),
    NodeSpec("demo_herb_east_backup", "herb_backup", power_policy="battery"),
    NodeSpec("demo_balcony_climate", "balcony_climate"),
    NodeSpec("demo_balcony_camera", "balcony_camera", has_camera=True),
    NodeSpec("demo_balcony_light", "balcony_light"),
    NodeSpec("demo_balcony_air_aux", "balcony_air_aux"),
    NodeSpec("demo_balcony_reserve", "reserve", lag_minutes=2880),
)


def device_config(node: NodeSpec) -> dict:
    """Return config payload using only broadly supported driver types where possible."""
    devices: dict[str, object] = {}
    p = node.metrics_profile
    if p == "reservoir":
        devices = {
            "ph_1": {"pin": 36, "type": "generic_analog", "params": {"v_min": 900, "v_max": 3100, "out_min": 4.0, "out_max": 8.0, "unit": "pH"}},
            "ec_1": {"pin": 39, "type": "generic_analog", "params": {"v_min": 620, "v_max": 3600, "out_min": 0, "out_max": 3000, "unit": "µS/cm"}},
            "water_temp_1": {"pin": 4, "type": "ds18b20", "rom": "28ff641d6218034a"},
            "water_level_1": {"pin": 34, "type": "generic_analog", "params": {"v_min": 820, "v_max": 3150, "out_min": 0, "out_max": 100, "unit": "%"}},
        }
    elif p == "doser":
        devices = {
            "dose_volume_24h": {"pin": 35, "type": "generic_analog", "params": {"v_min": 0, "v_max": 4095, "out_min": 0, "out_max": 100, "unit": "ml"}},
            "pump_pressure_1": {"pin": 32, "type": "generic_analog", "params": {"v_min": 0, "v_max": 4095, "out_min": 0, "out_max": 2, "unit": "bar"}},
        }
    elif p in {"reservoir_backup", "reserve"}:
        devices = {"water_level_1": {"pin": 34, "type": "generic_analog", "params": {"v_min": 800, "v_max": 3150, "out_min": 0, "out_max": 100, "unit": "%"}}}
    elif p in {"climate", "balcony_climate"}:
        devices = {"bme280_1": {"pin": None, "type": "bme280"}, "bh1750_1": {"pin": None, "type": "bh1750"}}
    elif p in {"air_aux", "balcony_air_aux"}:
        devices = {"bme280_1": {"pin": None, "type": "bme280"}}
    elif p in {"bed_west", "bed_aux", "bed_probe", "herb", "herb_backup"}:
        devices = {
            "soil_moisture_1": {"pin": 32, "type": "analog_soil", "params": {"v_min": 1180, "v_max": 3320, "out_min": 100, "out_max": 0, "unit": "%"}},
            "soil_temp_1": {"pin": 4, "type": "ds18b20", "rom": "28ff5b8e62180411"},
        }
    elif p in {"camera", "balcony_camera"}:
        devices = {"bh1750_1": {"pin": None, "type": "bh1750"}}
    elif p in {"balcony_light"}:
        devices = {"bh1750_1": {"pin": None, "type": "bh1750"}}
    elif p == "bed_backup":
        devices = {"soil_moisture_1": {"pin": 32, "type": "analog_soil", "params": {"v_min": 1200, "v_max": 3400, "out_min": 100, "out_max": 0, "unit": "%"}}}

    base_interval = 900 if node.power_policy == "wired" else 3600
    battery_power = node.power_policy in {"battery", "backup"}
    return {
        "power_policy": node.power_policy,
        "sbm_enabled": battery_power,
        "power_io": {
            "battery_adc_pin": 35 if battery_power else None,
            "battery_voltage_divider": 2.0 if battery_power else None,
            "usb_detect_pin": 33 if node.power_policy == "backup" else None,
        },
        "battery_curve": None,
        "devices": devices,
        "intervals": {device_id: base_interval for device_id in devices},
        "camera": (
            {
                "snapshot_interval": base_interval,
                "snapshot_resolution": "vga",
                "storage_mode": "hub",
            }
            if node.has_camera
            else None
        ),
    }


def insert_demo_nodes(conn: sqlite3.Connection, now: datetime) -> None:
    """Populate a fresh, migrated test database in the caller's transaction."""
    created = iso(now - timedelta(days=90))
    conn.execute(
        "INSERT INTO gardens (garden_id, name, created_at, updated_at) "
        "VALUES ('demo_garden', 'Test garden', ?, ?)",
        (created, created),
    )
    for node in NODES:
        battery = node.power_policy == "battery"
        board = "bp_firebeetle" if battery else "bp_devkit30"
        if node.has_camera:
            board = "bp_esp32cam"
        conn.execute(
            """INSERT INTO nodes (
                   node_id, name, garden_id, board_profile_id, board_identity_source,
                   provisioning_state, has_camera, psram_size, discovered_at,
                   provisioned_at, created_at, updated_at)
               VALUES (?, ?, 'demo_garden', ?, 'reported', 'provisioned',
                       ?, ?, ?, ?, ?, ?)""",
            (node.node_id, node.node_id, board, node.has_camera,
             4 * 1024 * 1024 if node.has_camera else 0, created, created, created, created),
        )
        conn.execute(
            """INSERT INTO node_runtime_state (
                   node_id, last_seen_at, connectivity_status, power_policy,
                   runtime_mode, created_at, updated_at)
               VALUES (?, ?, 'unknown', ?, ?, ?, ?)""",
            (node.node_id, iso(now - timedelta(minutes=node.lag_minutes)),
             node.power_policy, "sleep_cycle" if battery else "continuous",
             created, iso(now)),
        )
        conn.execute(
            """INSERT INTO node_config_revisions (
                   node_id, config_version, payload_json, origin, created_at)
               VALUES (?, 1, ?, 'onboarding', ?)""",
            (node.node_id, json.dumps(device_config(node), sort_keys=True), created),
        )
        conn.execute(
            """INSERT INTO node_config_state (
                   node_id, desired_config_version, last_sent_config_version,
                   last_applied_config_version, sync_status, confirmation_source,
                   created_at, updated_at)
               VALUES (?, 1, 1, 1, 'in_sync', 'cmd_ack', ?, ?)""",
            (node.node_id, created, created),
        )

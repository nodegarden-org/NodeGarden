"""
Hub configuration from environment variables.

All values match the docker-compose.yml environment section.
Defaults match the Compose defaults where applicable.
"""

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    # SQLite
    sqlite_path: str = ""
    sqlite_busy_timeout_ms: int = 5000

    # InfluxDB
    influxdb_url: str = "http://influxdb:8086"
    influxdb_db: str = "nodegarden"

    # MQTT
    mqtt_broker_host: str = "mosquitto"
    mqtt_broker_port: int = 1883
    mqtt_client_id: str = "nodegarden-hub"
    mqtt_reconnect_min_delay: int = 1
    mqtt_reconnect_max_delay: int = 30

    # Storage paths
    snapshot_storage_path: str = "/data/snapshots"
    timelapse_storage_path: str = "/data/timelapse"
    firmware_storage_path: str = "/data/firmware"
    # Released firmware target bundles. Empty means "next to the hub package",
    # which resolves identically in a source checkout and in the image.
    firmware_targets_path: str = ""

    # Hub address (used in OTA payloads as the URL nodes download from)
    hub_base_url: str = "http://nodegarden.local:8000"

    # Runtime
    tz: str = "UTC"


def load_settings() -> Settings:
    """Load settings from environment variables."""
    return Settings(
        sqlite_path=os.environ.get(
            "NODEGARDEN_SQLITE_PATH", "/data/sqlite/nodegarden.db"
        ),
        influxdb_url=os.environ.get("INFLUXDB_URL", "http://influxdb:8086"),
        influxdb_db=os.environ.get("INFLUXDB_DB", "nodegarden"),
        mqtt_broker_host=os.environ.get("MQTT_BROKER_HOST", "mosquitto"),
        mqtt_broker_port=int(os.environ.get("MQTT_BROKER_PORT", "1883")),
        snapshot_storage_path=os.environ.get(
            "SNAPSHOT_STORAGE_PATH", "/data/snapshots"
        ),
        timelapse_storage_path=os.environ.get(
            "TIMELAPSE_STORAGE_PATH", "/data/timelapse"
        ),
        firmware_storage_path=os.environ.get(
            "FIRMWARE_STORAGE_PATH", "/data/firmware"
        ),
        firmware_targets_path=os.environ.get("FIRMWARE_TARGETS_PATH", ""),
        hub_base_url=os.environ.get(
            "HUB_BASE_URL", "http://nodegarden.local:8000"
        ),
        tz=os.environ.get("TZ", "UTC"),
    )

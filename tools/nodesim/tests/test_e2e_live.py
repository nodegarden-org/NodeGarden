"""Opt-in lifecycle test against a complete, already-running hub stack."""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import pytest

from nodesim.runner import Simulator
from nodesim.scenario import BrokerConfig, NodeConfig, Scenario


pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        os.environ.get("NODESIM_E2E") != "1" or not os.environ.get("NODESIM_MQTT_PASSWORD"),
        reason="set NODESIM_E2E=1 and NODESIM_MQTT_PASSWORD to run against a live stack",
    ),
]


class HubAPI:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")

    def request(self, method: str, path: str, body=None, query=None):
        url = self.base_url + path
        if query:
            url += "?" + urlencode(query)
        data = json.dumps(body).encode() if body is not None else None
        request = Request(
            url, data=data, method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=10) as response:
                raw = response.read()
                return json.loads(raw) if raw else None
        except HTTPError as exc:
            detail = exc.read().decode(errors="replace")
            raise AssertionError(f"{method} {path} returned {exc.code}: {detail}") from exc

    def get(self, path, query=None):
        return self.request("GET", path, query=query)

    def post(self, path, body):
        return self.request("POST", path, body)

    def patch(self, path, body):
        return self.request("PATCH", path, body)

    def delete(self, path):
        return self.request("DELETE", path)


def wait_for(description, probe, predicate=lambda value: bool(value), timeout=45):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = probe()
        if predicate(last):
            return last
        time.sleep(1)
    raise AssertionError(f"timed out waiting for {description}; last value: {last!r}")


def make_scenario(node_id: str) -> Scenario:
    password = os.environ["NODESIM_MQTT_PASSWORD"]
    broker = BrokerConfig(
        host=os.environ.get("NODESIM_MQTT_HOST", "127.0.0.1"),
        port=int(os.environ.get("NODESIM_MQTT_PORT", "1883")),
        username=os.environ.get("NODESIM_MQTT_USERNAME", "nodegarden_nodes"),
        password=password,
    )
    config = {
        "power_policy": "wired", "sbm_enabled": False,
        "power_io": None, "battery_curve": None,
        "devices": {"water_temp_1": {"type": "ds18b20", "pin": 4}},
        "intervals": {"water_temp_1": 5}, "camera": None,
    }
    node = NodeConfig(
        node_id=node_id, board_profile="esp32-devkit-v1",
        ip="192.168.1.247", fw_version="sim-e2e", config=config,
        values={"water_temp_1": {"start": 21.5}}, provisioned=False,
    )
    return Scenario(broker=broker, nodes=[node], tick_seconds=0.1, seed=10)


def test_node_lifecycle_through_mqtt_ingestion_storage_and_api():
    """Run with NODESIM_E2E=1; this takes roughly two minutes."""
    api = HubAPI(os.environ.get("NODESIM_API_URL", "http://127.0.0.1"))
    api.get("/api/health")
    node_id = secrets.token_hex(3)
    simulator = Simulator(make_scenario(node_id))
    tick_stop = threading.Event()
    tick_thread = threading.Thread(
        target=lambda: _tick_until_stopped(simulator, tick_stop), daemon=True
    )
    garden_id = None
    original_settings = {}
    started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    try:
        # Use the smallest public, valid liveness settings so this remains a
        # practical live-stack test. They are restored in finally.
        for key, value in (("multiplier", 1), ("offline_grace_seconds", 30)):
            original_settings[key] = api.get(f"/api/settings/{key}")["value"]
            api.patch(f"/api/settings/{key}", {"value": value})

        simulator.start()
        tick_thread.start()
        discovered = wait_for(
            "retained MQTT discovery",
            lambda: api.get("/api/nodes/discovered")["items"],
            lambda items: any(item["node_id"] == node_id for item in items),
        )
        assert next(item for item in discovered if item["node_id"] == node_id)["fw_version"] == "sim-e2e"

        garden = api.post("/api/gardens", {"name": f"nodesim-e2e-{node_id}"})
        garden_id = garden["garden_id"]
        api.patch(
            f"/api/nodes/{node_id}",
            {"name": "Node simulator E2E", "garden_id": garden_id},
        )

        config_body = {
            "power_policy": "wired",
            "devices": {"water_temp_1": {"type": "ds18b20", "pin": 4}},
            "intervals": {"water_temp_1": 5},
        }
        api.post(f"/api/nodes/{node_id}/config", config_body)
        config_state = wait_for(
            "config ack and in_sync state",
            lambda: api.get(f"/api/nodes/{node_id}/config"),
            lambda state: state["sync_status"] == "in_sync",
            timeout=60,
        )
        assert config_state["applied_version"] == config_state["desired_version"]

        readings = wait_for(
            "measurement in InfluxDB",
            lambda: api.get("/api/data/sensors/latest", {"node_id": node_id})["items"],
            lambda items: any(
                item["measurement_id"] == "water_temp_1" and item["state"] == "ok"
                for item in items
            ),
            timeout=45,
        )
        assert next(item for item in readings if item["measurement_id"] == "water_temp_1")["unit"] == "°C"

        simulator.control({"action": "silence", "node_id": node_id})
        stale = wait_for(
            "online to stale transition",
            lambda: api.get(f"/api/nodes/{node_id}"),
            lambda node: node["connectivity_status"] == "stale",
            timeout=80,
        )
        assert stale["offline_since"] is None
        offline = wait_for(
            "stale to offline transition",
            lambda: api.get(f"/api/nodes/{node_id}"),
            lambda node: node["connectivity_status"] == "offline",
            timeout=110,
        )
        assert offline["offline_since"] is not None

        events = api.get(
            f"/api/nodes/{node_id}/events",
            {"category": "connectivity", "since": started_at, "limit": 200},
        )["items"]
        codes = [event["code"] for event in events]
        assert codes.count("node_connectivity_stale") == 1
        assert codes.count("node_connectivity_offline") == 1

        simulator.control({"action": "resume", "node_id": node_id})
        online = wait_for(
            "offline to online recovery",
            lambda: api.get(f"/api/nodes/{node_id}"),
            lambda node: node["connectivity_status"] == "online",
            timeout=30,
        )
        assert online["offline_since"] is None
    finally:
        tick_stop.set()
        if tick_thread.is_alive():
            tick_thread.join(2)
        simulator.stop()
        try:
            api.delete(f"/api/nodes/{node_id}")
        except Exception:
            pass
        if garden_id:
            try:
                api.delete(f"/api/gardens/{garden_id}")
            except Exception:
                pass
        for key, value in original_settings.items():
            try:
                api.patch(f"/api/settings/{key}", {"value": value})
            except Exception:
                pass


def _tick_until_stopped(simulator: Simulator, stopped: threading.Event) -> None:
    while not stopped.is_set():
        simulator.tick()
        stopped.wait(0.1)

import json
import random

from nodesim.node import SimulatedNode
from nodesim.scenario import BrokerConfig, NodeConfig, load_scenario

from fakes import FakeMQTT


class Clock:
    value = 1710700000.9

    def __call__(self):
        return self.value


def test_smoke_scenario_publishes_contract_payloads():
    scenario = load_scenario("scenarios/smoke.json")
    mqtt = FakeMQTT()
    node = SimulatedNode(
        scenario.nodes[0], scenario.broker, mqtt_client=mqtt,
        clock=Clock(), rng=random.Random(1),
    )
    node.connect()

    assert node.tick() == 0
    assert {item[0] for item in mqtt.published} == {
        "nodegarden/a10b01/water_temp_1",
        "nodegarden/a10b01/air_temp_1",
        "nodegarden/a10b01/humidity_1",
        "nodegarden/a10b01/pressure_1",
    }
    payloads = [json.loads(item[1]) for item in mqtt.published]
    assert {payload["ts"] for payload in payloads} == {1710700000}
    assert all(item[2] == 1 for item in mqtt.published)
    required = {
        "value", "unit", "ts", "power_policy", "runtime_mode",
        "fw_version", "rssi", "diagnostics",
    }
    assert all(required <= payload.keys() for payload in payloads)
    assert all("ip" not in payload for payload in payloads)
    assert all("raw" not in payload for payload in payloads)
    assert all("battery" not in payload and "usb_present" not in payload for payload in payloads)


def test_analog_payload_has_raw_and_conditional_power_fields():
    spec = NodeConfig(
        node_id="abcdef", board_profile="devkit", ip="192.168.1.9",
        fw_version="sim", values={}, provisioned=True, config={
            "power_policy": "backup", "sbm_enabled": False,
            "power_io": {"battery_adc_pin": 36, "battery_voltage_divider": 2, "usb_detect_pin": 33},
            "battery_curve": None,
            "devices": {"ph_1": {"type": "analog_ph", "pin": 35}},
            "intervals": {"ph_1": 300}, "camera": None,
        },
    )
    mqtt = FakeMQTT()
    node = SimulatedNode(spec, BrokerConfig(), mqtt_client=mqtt, clock=Clock())
    node.connect()
    payload = json.loads(mqtt.published[0][1])
    assert isinstance(payload["raw"], int)
    assert payload["usb_present"] is True
    assert set(payload["battery"]) == {"voltage", "percent"}

import json

from nodesim.node import SimulatedNode
from nodesim.scenario import BrokerConfig, NodeConfig

from fakes import FakeMQTT


def configured_node(*, reject_config=None):
    mqtt = FakeMQTT()
    spec = NodeConfig(
        node_id="c0ffee", board_profile="devkit", ip="192.168.1.8",
        fw_version="sim", provisioned=True, config_version=4,
        reject_config=reject_config, values={}, hardware={}, config={
            "power_policy": "wired", "sbm_enabled": False, "power_io": None,
            "battery_curve": None,
            "devices": {"water_temp_1": {"type": "ds18b20", "pin": 4}},
            "intervals": {"water_temp_1": 20}, "camera": None,
        },
    )
    node = SimulatedNode(
        spec, BrokerConfig(), mqtt_client=mqtt, clock=lambda: 1000,
        restart_delay=0, sleeper=lambda _: None,
    )
    node.connect()
    return node, mqtt


def deliver(mqtt, payload):
    mqtt.deliver("nodegarden/c0ffee/cmd", json.dumps(payload).encode())


def last_payload(mqtt):
    return json.loads(mqtt.published[-1][1])


def test_live_config_changes_devices_and_runs_full_restart_path():
    node, mqtt = configured_node()
    deliver(mqtt, {
        "cmd": "config", "config_version": 5, "power_policy": "wired",
        "devices": {"light_1": {"type": "bh1750", "bus": "i2c"}},
        "intervals": {"light_1": 7},
    })
    # Ack is published before the restart worker reconnects.
    config_acks = [json.loads(p[1]) for p in mqtt.published if p[0].endswith("/status")]
    assert config_acks[-1] == {
        "cmd": "config", "status": "applied", "config_version": 5,
        "restart": True,
    }
    node.wait_for_restart()
    assert node.spec.config["intervals"] == {"light_1": 7}
    assert set(node.next_due) == {"light_1"}
    assert len(mqtt.connections) == 2
    assert mqtt.disconnects == 1
    assert mqtt.loop_stops == 1
    assert mqtt.subscriptions[-1] == ("nodegarden/c0ffee/cmd", 1)
    assert node.tick() == 0
    assert mqtt.published[-1][0] == "nodegarden/c0ffee/light_1"


def test_supported_commands_ack_and_missing_capabilities_reject():
    node, mqtt = configured_node()
    for cmd in ("find", "on_demand", "sleep"):
        deliver(mqtt, {"cmd": cmd})
        assert last_payload(mqtt) == {"cmd": cmd, "status": "applied"}
    for cmd in ("calibrate", "calibrate_save", "calibrate_abort", "ota", "image_ack"):
        deliver(mqtt, {"cmd": cmd})
        assert last_payload(mqtt) == {
            "cmd": cmd, "status": "rejected", "reason": "not_supported_by_simulator"
        }


def test_scenario_can_reject_config_with_reason():
    node, mqtt = configured_node(reject_config="scenario_rejection")
    deliver(mqtt, {
        "cmd": "config", "config_version": 5, "power_policy": "wired",
        "devices": {"light_1": {"type": "bh1750", "bus": "i2c"}},
        "intervals": {"light_1": 7},
    })
    assert last_payload(mqtt) == {
        "cmd": "config", "status": "rejected", "reason": "scenario_rejection"
    }
    assert node.config_version == 4
    assert mqtt.disconnects == 0

import json

from nodesim.node import SimulatedNode
from nodesim.scenario import BrokerConfig, NodeConfig

from fakes import FakeMQTT


def node_spec(provisioned=False):
    return NodeConfig(
        node_id="dd1e3f", board_profile="devkit", ip="192.168.1.47",
        fw_version="sim-0.1.0", provisioned=provisioned, values={}, hardware={},
        config={
            "power_policy": "wired", "sbm_enabled": False, "power_io": None,
            "battery_curve": None,
            "devices": {"water_temp_1": {"type": "ds18b20", "pin": 4}},
            "intervals": {"water_temp_1": 5}, "camera": None,
        },
    )


def test_unprovisioned_discovery_waits_then_clears_registration_and_reads():
    mqtt = FakeMQTT()
    node = SimulatedNode(node_spec(), BrokerConfig(), mqtt_client=mqtt, clock=lambda: 1000)
    node.connect()

    assert mqtt.subscriptions == [("nodegarden/unprovisioned/dd1e3f/cmd", 1)]
    topic, raw, qos, retained = mqtt.published[0]
    assert topic.endswith("/hardware_info")
    assert qos == 1 and retained is True
    hardware = json.loads(raw)
    assert hardware["node_id"] == "dd1e3f"
    assert hardware["discovered"]["onewire"]["ds18b20"]
    assert node.tick() == 0

    command = {
        "cmd": "config", "config_version": 7, "power_policy": "wired",
        "devices": {"water_temp_1": {"type": "ds18b20", "pin": 4}},
        "intervals": {"water_temp_1": 5},
    }
    mqtt.deliver("nodegarden/unprovisioned/dd1e3f/cmd", json.dumps(command).encode())

    ack = json.loads(mqtt.published[1][1])
    assert ack == {"cmd": "config", "status": "applied", "config_version": 7}
    assert mqtt.published[2] == (
        "nodegarden/unprovisioned/dd1e3f/hardware_info", b"", 1, True
    )
    assert mqtt.subscriptions == [("nodegarden/dd1e3f/cmd", 1)]
    measurement = json.loads(mqtt.published[3][1])
    assert measurement["ts"] == 1000
    assert node.provisioned is True


def test_preprovisioned_node_skips_discovery():
    mqtt = FakeMQTT()
    node = SimulatedNode(node_spec(provisioned=True), BrokerConfig(), mqtt_client=mqtt, clock=lambda: 1000)
    node.connect()
    assert mqtt.subscriptions == [("nodegarden/dd1e3f/cmd", 1)]
    assert mqtt.published[0][0] == "nodegarden/dd1e3f/water_temp_1"
    assert node.tick() == 0


def test_find_before_provisioning_acks_on_unprovisioned_status():
    mqtt = FakeMQTT()
    node = SimulatedNode(node_spec(), BrokerConfig(), mqtt_client=mqtt, clock=lambda: 1000)
    node.connect()
    mqtt.deliver("nodegarden/unprovisioned/dd1e3f/cmd", b'{"cmd":"find"}')
    assert mqtt.published[-1][0] == "nodegarden/unprovisioned/dd1e3f/status"
    assert json.loads(mqtt.published[-1][1]) == {"cmd": "find", "status": "applied"}
    assert node.provisioned is False

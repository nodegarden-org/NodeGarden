import json

from nodesim.control import ControlServer, send_request
from nodesim.runner import Simulator
from nodesim.scenario import load_scenario

from fakes import FakeMQTT


def running_smoke():
    scenario = load_scenario("scenarios/smoke.json")
    clients = {}

    def factory(node_id):
        clients[node_id] = FakeMQTT()
        return clients[node_id]

    simulator = Simulator(scenario, client_factory=factory, clock=lambda: 1000)
    simulator.start()
    return simulator, clients["a10b01"]


def test_controls_silence_resume_error_drift_and_status():
    simulator, mqtt = running_smoke()
    node = simulator.nodes["a10b01"]
    assert simulator.control({"action": "silence", "node_id": node.node_id})["ok"]
    assert node.tick() == 0 and node.silent

    before = len(mqtt.published)
    simulator.control({"action": "resume", "node_id": node.node_id})
    assert len(mqtt.published) > before

    simulator.control({
        "action": "error", "node_id": node.node_id,
        "measurement_id": "water_temp_1", "reason": "read_failed",
    })
    error = json.loads(mqtt.published[-1][1])
    assert error["error"] == "read_failed" and error["device"] == "water_temp_1"
    assert "value" not in error and "unit" not in error and "raw" not in error

    simulator.control({
        "action": "drift", "node_id": node.node_id,
        "measurement_id": "water_temp_1", "target": 99,
    })
    assert json.loads(mqtt.published[-1][1])["value"] == 99
    status = simulator.control({"action": "status"})
    assert status["nodes"][0]["node_id"] == "a10b01"


def test_restart_control_uses_full_restart_path():
    simulator, mqtt = running_smoke()
    node = simulator.nodes["a10b01"]
    node.restart_delay = 0
    node.sleeper = lambda _: None
    node.silence()
    published_before = len(mqtt.published)
    simulator.control({"action": "restart", "node_id": node.node_id})
    node.wait_for_restart()
    assert len(mqtt.connections) == 2
    assert mqtt.disconnects == 1
    assert mqtt.subscriptions[-1] == ("nodegarden/a10b01/cmd", 1)
    assert node.silent is False
    assert len(mqtt.published) > published_before


def test_json_lines_control_server_is_scriptable():
    simulator, _ = running_smoke()
    server = ControlServer("127.0.0.1", 0, simulator.control)
    server.start()
    try:
        response = send_request(*server.address, {"action": "status"})
        assert response["ok"] is True
        response = send_request(
            *server.address, {"action": "silence", "node_id": "a10b01"}
        )
        assert response["node"]["silent"] is True
    finally:
        server.stop()

from pathlib import Path

import pytest

from nodesim.runner import Simulator
from nodesim.scenario import load_scenario

from fakes import FakeMQTT


@pytest.mark.parametrize("name,count", [("smoke", 1), ("garden", 4), ("trouble", 3)])
def test_shipped_scenarios_are_valid(name, count):
    scenario = load_scenario(Path("scenarios") / f"{name}.json")
    assert len(scenario.nodes) == count
    assert len({node.node_id for node in scenario.nodes}) == count


def test_one_runner_connects_every_node():
    scenario = load_scenario("scenarios/garden.json")
    clients = {}

    def factory(node_id):
        clients[node_id] = FakeMQTT()
        return clients[node_id]

    simulator = Simulator(scenario, client_factory=factory, clock=lambda: 1000)
    simulator.start()
    assert set(clients) == {node.node_id for node in scenario.nodes}
    assert all(client.connections for client in clients.values())
    assert all(node.provisioned is False for node in simulator.nodes.values())


def test_trouble_scenario_silences_and_drifts():
    scenario = load_scenario("scenarios/trouble.json")
    now = [1000.0]
    clients = {}

    def factory(node_id):
        clients[node_id] = FakeMQTT()
        return clients[node_id]

    simulator = Simulator(scenario, client_factory=factory, clock=lambda: now[0])
    simulator.start()
    drifting = simulator.nodes["bad003"]
    first = drifting.generator._current["ph_1"]
    now[0] += 5
    simulator.tick()
    assert drifting.generator._current["ph_1"] > first
    now[0] += 15
    simulator.tick()
    assert simulator.nodes["bad002"].silent is True


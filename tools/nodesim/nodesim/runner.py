"""Multi-node simulator process orchestration."""

from __future__ import annotations

import random

from .node import SimulatedNode
from .scenario import Scenario


class Simulator:
    def __init__(self, scenario: Scenario, *, client_factory=None, clock=None):
        master = random.Random(scenario.seed)
        self.scenario = scenario
        self.nodes: dict[str, SimulatedNode] = {}
        for spec in scenario.nodes:
            kwargs = {"rng": random.Random(master.getrandbits(64))}
            if client_factory is not None:
                kwargs["mqtt_client"] = client_factory(spec.node_id)
            if clock is not None:
                kwargs["clock"] = clock
            self.nodes[spec.node_id] = SimulatedNode(spec, scenario.broker, **kwargs)

    def start(self) -> None:
        for node in self.nodes.values():
            node.connect()

    def tick(self) -> int:
        return sum(node.tick() for node in self.nodes.values())

    def stop(self) -> None:
        for node in self.nodes.values():
            node.stop()

    def control(self, request: dict) -> dict:
        action = request.get("action")
        if action == "status":
            node_id = request.get("node_id")
            if node_id:
                return {"ok": True, "nodes": [self._node(node_id).status()]}
            return {"ok": True, "nodes": [node.status() for node in self.nodes.values()]}

        node = self._node(request.get("node_id"))
        if action == "silence":
            node.silence()
        elif action == "resume":
            node.resume()
        elif action == "error":
            node.emit_error(str(request.get("measurement_id", "")), str(request.get("reason", "read_failed")))
        elif action == "drift":
            node.drift(str(request.get("measurement_id", "")), float(request["target"]))
        elif action == "restart":
            node.restart()
        elif action == "ip":
            node.set_ip(str(request["ip"]))
        elif action == "camera_state":
            node.set_camera_state(
                str(request["state"]),
                (str(request["failure_code"]) if request.get("failure_code") else None),
            )
        elif action == "camera_capture":
            node.emit_camera(
                str(request["capture_id"]),
                resolution=str(request.get("resolution", "svga")),
            )
        else:
            raise ValueError(f"unknown action {action!r}")
        return {"ok": True, "node": node.status(), "action": action}

    def _node(self, node_id) -> SimulatedNode:
        if not isinstance(node_id, str) or node_id not in self.nodes:
            raise ValueError(f"unknown node_id {node_id!r}")
        return self.nodes[node_id]

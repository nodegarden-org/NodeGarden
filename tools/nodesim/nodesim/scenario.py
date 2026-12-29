"""JSON scenario loading and validation."""

from __future__ import annotations

import json
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .contracts import normalize, validate


@dataclass(frozen=True)
class BrokerConfig:
    host: str = "127.0.0.1"
    port: int = 1883
    username: str | None = None
    password: str | None = None
    keepalive: int = 60


@dataclass(frozen=True)
class ControlConfig:
    host: str = "127.0.0.1"
    port: int = 8765


@dataclass
class NodeConfig:
    node_id: str
    board_profile: str
    ip: str
    fw_version: str
    config: dict[str, Any]
    values: dict[str, dict[str, Any]] = field(default_factory=dict)
    provisioned: bool = False
    hardware: dict[str, Any] = field(default_factory=dict)
    config_version: int = 0
    reject_config: str | None = None
    garden: str | None = None
    system: str | None = None
    silence_after: float | None = None
    node_generation: str | None = None
    #: This BOARD can host the reference camera — a design fact, separate from
    #: whether one is configured and from whether one came up.
    camera_capable: bool = False
    camera_state: str = "not_supported"
    camera_sensor: str | None = None
    camera_failure_code: str | None = None


@dataclass
class Scenario:
    broker: BrokerConfig
    nodes: list[NodeConfig]
    control: ControlConfig = ControlConfig()
    tick_seconds: float = 0.25
    seed: int | None = None


def generate_node_id() -> str:
    """Generate the lowercase last-three-MAC-bytes representation."""
    return secrets.token_hex(3)


def _node_id(raw: Any) -> str:
    if raw in (None, "auto"):
        return generate_node_id()
    value = str(raw)
    if len(value) != 6 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError(f"node_id must be six lowercase hex characters: {value!r}")
    return value


def _parse_node(raw: dict[str, Any], index: int) -> NodeConfig:
    camera = raw.get("camera")
    hardware = dict(raw.get("hardware", {}))
    camera_capable = bool(
        isinstance(camera, dict)
        or hardware.get("camera_module")
        or raw.get("board_profile") == "bp_esp32cam"
    )
    config = normalize({
        "power_policy": raw.get("power_policy", "wired"),
        "sbm_enabled": raw.get("sbm_enabled", False),
        "power_io": raw.get("power_io"),
        "battery_curve": raw.get("battery_curve"),
        "devices": raw.get("devices", {}),
        "intervals": raw.get("intervals", {}),
        "camera": camera,
    })
    errors = validate(
        config,
        has_camera=camera_capable,
        psram_size=int(hardware.get("psram_size", 4 * 1024 * 1024 if camera_capable else 0)),
    )
    if errors:
        details = "; ".join(f"{e['field']}: {e['message']}" for e in errors)
        raise ValueError(f"nodes[{index}] has invalid config: {details}")
    return NodeConfig(
        node_id=_node_id(raw.get("node_id")),
        board_profile=str(raw.get("board_profile", "esp32-devkit-v1")),
        ip=str(raw.get("ip", f"192.168.1.{100 + index}")),
        fw_version=str(raw.get("fw_version", "sim-0.1.0")),
        config=config,
        values=dict(raw.get("values", {})),
        provisioned=bool(raw.get("provisioned", False)),
        hardware=hardware,
        config_version=int(raw.get("config_version", 0)),
        reject_config=(
            str(raw["reject_config"])
            if raw.get("reject_config") not in (None, False)
            else None
        ),
        garden=raw.get("garden"),
        system=raw.get("system"),
        silence_after=(
            float(raw["silence_after"]) if raw.get("silence_after") is not None else None
        ),
        node_generation=(
            str(raw["node_generation"]) if raw.get("node_generation") else None
        ),
        camera_capable=camera_capable,
        camera_state=str(raw.get(
            "camera_state", "ready" if camera_capable else "not_supported"
        )),
        camera_sensor=("OV2640" if camera_capable else None),
        camera_failure_code=(
            str(raw["camera_failure_code"])
            if raw.get("camera_failure_code") else None
        ),
    )


def load_scenario(path: str | Path) -> Scenario:
    source = Path(path)
    try:
        raw = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid JSON in {source}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("scenario root must be a JSON object")
    raw_nodes = raw.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise ValueError("scenario must contain at least one node")
    broker_raw = raw.get("broker", {})
    control_raw = raw.get("control", {})
    broker = BrokerConfig(
        host=str(broker_raw.get("host", "127.0.0.1")),
        port=int(broker_raw.get("port", 1883)),
        username=broker_raw.get("username"),
        password=broker_raw.get("password"),
        keepalive=int(broker_raw.get("keepalive", 60)),
    )
    nodes = [_parse_node(raw_node, index) for index, raw_node in enumerate(raw_nodes)]
    node_ids = [node.node_id for node in nodes]
    if len(node_ids) != len(set(node_ids)):
        raise ValueError("node_id values must be unique within a scenario")
    return Scenario(
        broker=broker,
        nodes=nodes,
        control=ControlConfig(
            host=str(control_raw.get("host", "127.0.0.1")),
            port=int(control_raw.get("port", 8765)),
        ),
        tick_seconds=float(raw.get("tick_seconds", 0.25)),
        seed=raw.get("seed"),
    )

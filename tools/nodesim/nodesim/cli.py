"""Command-line entry point."""

from __future__ import annotations

import argparse
import os
import time
from dataclasses import replace

from .control import ControlServer
from .runner import Simulator
from .scenario import load_scenario


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="NodeGarden MQTT node simulator")
    parser.add_argument("scenario", help="path to a JSON scenario")
    parser.add_argument("--mqtt-host", help="override broker host from the scenario")
    parser.add_argument("--mqtt-port", type=int, help="override broker port")
    parser.add_argument("--mqtt-username", help="override broker username")
    parser.add_argument("--control-host")
    parser.add_argument("--control-port", type=int)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    scenario = load_scenario(args.scenario)
    scenario.broker = replace(
        scenario.broker,
        host=args.mqtt_host or scenario.broker.host,
        port=args.mqtt_port or scenario.broker.port,
        username=(
            args.mqtt_username
            or os.environ.get("NODESIM_MQTT_USERNAME")
            or scenario.broker.username
        ),
        password=os.environ.get("NODESIM_MQTT_PASSWORD", scenario.broker.password),
    )
    simulator = Simulator(scenario)
    simulator.start()
    control = ControlServer(
        args.control_host or scenario.control.host,
        args.control_port if args.control_port is not None else scenario.control.port,
        simulator.control,
    )
    control.start()
    try:
        while True:
            simulator.tick()
            time.sleep(scenario.tick_seconds)
    except KeyboardInterrupt:
        return 0
    finally:
        control.stop()
        simulator.stop()


if __name__ == "__main__":
    raise SystemExit(main())

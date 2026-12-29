from nodesim.cli import build_parser


def test_cli_accepts_safe_broker_overrides_without_password_argument():
    args = build_parser().parse_args([
        "scenarios/smoke.json", "--mqtt-host", "hub.local",
        "--mqtt-port", "1884", "--mqtt-username", "nodes",
    ])
    assert args.mqtt_host == "hub.local"
    assert args.mqtt_port == 1884
    assert args.mqtt_username == "nodes"
    assert not hasattr(args, "mqtt_password")

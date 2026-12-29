import json
from http.client import IncompleteRead
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from nodesim.camera_fixture import CameraFixture, synthetic_jpeg
from nodesim.node import SimulatedNode
from nodesim.scenario import BrokerConfig, load_scenario

from fakes import FakeMQTT


def published(client, suffix):
    return [
        (topic, json.loads(payload))
        for topic, payload, _qos, _retain in client.published
        if topic.endswith(suffix)
    ]


def test_camera_scenario_publishes_status_before_capture_and_never_event_ip():
    spec = load_scenario("scenarios/camera.json").nodes[0]
    mqtt = FakeMQTT()
    node = SimulatedNode(spec, BrokerConfig(), mqtt_client=mqtt, clock=lambda: 1000)
    node.connect()

    runtime = published(mqtt, "/runtime_status")
    assert runtime and runtime[0][1] == {
        "node_generation": "gen_camera_sim",
        "ip": "192.168.8.42",
        "camera": {"state": "ready", "sensor": "OV2640", "failure_code": None},
    }
    node.emit_camera("0badf00d:1")
    camera = published(mqtt, "/camera")[-1][1]
    assert camera["capture_id"] == "0badf00d:1"
    assert "ip" not in camera and "url" not in camera and "path" not in camera
    assert mqtt.published.index(next(item for item in mqtt.published if item[0].endswith("/runtime_status"))) < len(mqtt.published) - 1


def test_camera_scenario_reboot_ip_and_state_transitions():
    spec = load_scenario("scenarios/camera.json").nodes[0]
    mqtt = FakeMQTT()
    node = SimulatedNode(
        spec, BrokerConfig(), mqtt_client=mqtt, clock=lambda: 1000,
        restart_delay=0, sleeper=lambda _: None,
    )
    node.connect()
    node.set_ip("192.168.8.77")
    node.set_camera_state("failed", "sensor_not_detected")
    node.set_camera_state("ready")
    node.restart()
    node.wait_for_restart()

    statuses = [payload for _topic, payload in published(mqtt, "/runtime_status")]
    assert statuses[-1]["node_generation"] == "gen_camera_sim"
    assert statuses[-1]["ip"] == "192.168.8.77"
    assert [item["camera"]["state"] for item in statuses][-3:] == [
        "failed", "ready", "ready"
    ]


def test_manual_capture_command_is_generation_safe_and_idempotent():
    spec = load_scenario("scenarios/camera.json").nodes[0]
    mqtt = FakeMQTT()
    node = SimulatedNode(spec, BrokerConfig(), mqtt_client=mqtt, clock=lambda: 1000)
    node.connect()
    topic = f"nodegarden/{node.node_id}/cmd"
    command = {
        "cmd": "camera_capture",
        "command_id": "cmd_manual_1",
        "node_generation": "gen_camera_sim",
    }

    mqtt.deliver(topic, json.dumps(command).encode())
    mqtt.deliver(topic, json.dumps(command).encode())

    events = [payload for _topic, payload in published(mqtt, "/camera")]
    acks = [payload for _topic, payload in published(mqtt, "/status")
            if payload.get("cmd") == "camera_capture"]
    assert len(events) == 1, "redelivery must not execute a second capture"
    assert events[0]["trigger_type"] == "manual"
    assert len(acks) == 2 and all(ack["status"] == "captured" for ack in acks)
    assert {ack["capture_id"] for ack in acks} == {events[0]["capture_id"]}

    node.restart()
    node.wait_for_restart()
    mqtt.deliver(topic, json.dumps(command).encode())
    assert len(published(mqtt, "/camera")) == 1
    recovered_ack = published(mqtt, "/status")[-1][1]
    assert recovered_ack["status"] == "rejected"
    assert recovered_ack["reason"] == "capture_failed"

    stale = {**command, "command_id": "cmd_stale", "node_generation": "gen_old"}
    mqtt.deliver(topic, json.dumps(stale).encode())
    assert len(published(mqtt, "/camera")) == 1
    stale_ack = published(mqtt, "/status")[-1][1]
    assert stale_ack["status"] == "rejected"
    assert stale_ack["reason"] == "invalid_command"

    node.camera_busy = True
    busy = {**command, "command_id": "cmd_busy"}
    mqtt.deliver(topic, json.dumps(busy).encode())
    assert len(published(mqtt, "/camera")) == 1
    assert published(mqtt, "/status")[-1][1]["reason"] == "camera_busy"


def test_camera_fixture_valid_unknown_duplicate_and_fault_modes():
    with CameraFixture() as fixture:
        host, port = fixture.address
        fixture.register("0badf00d:1")
        fixture.register("0badf00d:2", "wrong_capture_id")
        fixture.register("0badf00d:3", "wrong_content_type")
        fixture.register("0badf00d:4", "corrupt")
        fixture.register("0badf00d:5", "truncated")
        fixture.register("0badf00d:6", "empty")
        fixture.register("0badf00d:7", "oversized")
        fixture.register("0badf00d:8", "partial")
        fixture.register("0badf00d:9", "http_500")
        fixture.register("0badf00d:10", "timeout", delay_seconds=0.05)

        url = f"http://{host}:{port}/capture?capture_id=0badf00d%3A1"
        with urlopen(url, timeout=1) as response:
            first = response.read()
            assert response.headers["X-NodeGarden-Capture-Id"] == "0badf00d:1"
            assert response.headers.get_content_type() == "image/jpeg"
        with urlopen(url, timeout=1) as response:
            assert response.read() == first == synthetic_jpeg("0badf00d:1")
        assert fixture.request_count("0badf00d:1") == 2

        with pytest.raises(HTTPError) as unknown:
            urlopen(f"http://{host}:{port}/capture?capture_id=deadbeef%3A1", timeout=1)
        assert unknown.value.code == 404

        for capture_id in range(2, 11):
            mode_url = f"http://{host}:{port}/capture?capture_id=0badf00d%3A{capture_id}"
            try:
                with urlopen(mode_url, timeout=1) as response:
                    response.read()
            except (HTTPError, IncompleteRead, OSError):
                pass
            assert fixture.request_count(f"0badf00d:{capture_id}") == 1


# ---------------------------------------------------------------------------
# The camera-only onboarding scenario
# ---------------------------------------------------------------------------

def test_camera_onboarding_scenario_announces_board_and_camera_not_a_legacy_flag():
    """A fresh ESP32-CAM announces what the firmware actually publishes.

    Board identity and a camera runtime object — and deliberately NOT a
    `camera_module` boolean, which no firmware has ever sent. A simulator that
    invented it would hide the defect that made the hub record `camera: false`
    for a real camera node.
    """
    spec = load_scenario("scenarios/camera_onboarding.json").nodes[0]
    assert spec.provisioned is False
    assert spec.camera_capable is True
    assert spec.camera_state == "ready"
    assert spec.config["devices"] == {}, "camera-only means no sensors"

    mqtt = FakeMQTT()
    node = SimulatedNode(spec, BrokerConfig(), mqtt_client=mqtt, clock=lambda: 1000)
    node.connect()

    hardware = published(mqtt, "/hardware_info")[0][1]
    assert hardware["board_profile_id"] == "bp_esp32cam"
    assert hardware["camera"] == {
        "state": "ready", "sensor": "OV2640", "failure_code": None,
    }
    assert "camera_module" not in hardware, "the firmware publishes no such field"
    assert hardware["discovered"] == {"i2c": [], "onewire": {"ds18b20": []}}


def test_camera_onboarding_scenario_accepts_a_sensor_free_camera_config():
    """The node applies a config with zero devices and a camera object."""
    spec = load_scenario("scenarios/camera_onboarding.json").nodes[0]
    mqtt = FakeMQTT()
    node = SimulatedNode(spec, BrokerConfig(), mqtt_client=mqtt, clock=lambda: 1000)
    node.connect()

    mqtt.deliver(
        f"nodegarden/unprovisioned/{node.node_id}/cmd",
        json.dumps({
            "cmd": "config",
            "command_id": "cmd_1",
            "config_version": 1,
            "node_generation": "gen_1",
            "power_policy": "wired",
            "devices": {},
            "intervals": {},
            "camera": {
                "snapshot_interval": 900,
                "snapshot_resolution": "svga",
                "stream_resolution": "vga",
                "storage_mode": "hub",
            },
        }).encode(),
    )

    ack = published(mqtt, "/status")[-1][1]
    assert ack["cmd"] == "config"
    assert ack["status"] == "applied", ack
    assert node.provisioned is True
    assert node.spec.config["devices"] == {}


def test_a_camera_config_is_still_refused_on_a_board_with_no_camera():
    spec = load_scenario("scenarios/garden.json").nodes[0]
    mqtt = FakeMQTT()
    node = SimulatedNode(spec, BrokerConfig(), mqtt_client=mqtt, clock=lambda: 1000)
    node.connect()
    mqtt.deliver(
        f"nodegarden/unprovisioned/{node.node_id}/cmd",
        json.dumps({
            "cmd": "config", "command_id": "cmd_1", "config_version": 1,
            "power_policy": "wired", "devices": {}, "intervals": {},
            "camera": {"snapshot_interval": 900, "snapshot_resolution": "svga",
                       "stream_resolution": "vga", "storage_mode": "hub"},
        }).encode(),
    )
    ack = published(mqtt, "/status")[-1][1]
    assert ack["status"] == "rejected"


# ---------------------------------------------------------------------------
# CameraFixture: the live stream
# ---------------------------------------------------------------------------

def read_stream(fixture, limit_bytes=200_000, timeout=5):
    host, port = fixture.address
    with urlopen(f"http://{host}:{port}/stream", timeout=timeout) as response:
        return response.status, response.headers["Content-Type"], response.read(limit_bytes)


def test_stream_serves_the_frozen_multipart_contract():
    with CameraFixture() as fixture:
        fixture.set_stream("valid", frames=3)
        status, content_type, body = read_stream(fixture)

    assert status == 200
    assert content_type == "multipart/x-mixed-replace; boundary=frame"
    assert body.count(b"--frame\r\n") == 3
    assert body.count(b"Content-Type: image/jpeg\r\n") == 3
    assert body.endswith(b"--frame--\r\n")
    # Exact lengths, so a reader can count bytes rather than hunt for boundaries.
    assert b"Content-Length: " in body


def test_stream_frames_are_deterministic_and_distinguishable():
    # A proxy repeating one cached still and a proxy relaying a stream are
    # indistinguishable unless the frames differ.
    with CameraFixture() as fixture:
        fixture.set_stream("valid", frames=4)
        _status, _type, body = read_stream(fixture)

    for index in range(1, 5):
        assert f"NodeGarden capture frame {index}".encode() in body
    assert fixture.stream_frames_sent == 4
    assert fixture.stream_completed == 1


def test_stream_frames_are_legal_jpegs():
    with CameraFixture() as fixture:
        fixture.set_stream("valid", frames=2)
        _status, _type, body = read_stream(fixture)
    # SOI and EOI for each part. The fixture fabricates bytes; what is asserted
    # is that they are well formed, never that a sensor produced them.
    assert body.count(b"\xff\xd8") >= 2
    assert body.count(b"\xff\xd9") >= 2


@pytest.mark.parametrize("mode,status", [("http_409", 409), ("http_500", 500)])
def test_stream_upstream_error_modes(mode, status):
    with CameraFixture() as fixture:
        fixture.set_stream(mode)
        host, port = fixture.address
        with pytest.raises(HTTPError) as error:
            urlopen(f"http://{host}:{port}/stream", timeout=5)
        assert error.value.code == status


def test_stream_bad_boundary_is_still_multipart_but_not_the_contract():
    with CameraFixture() as fixture:
        fixture.set_stream("bad_boundary", frames=1)
        _status, content_type, body = read_stream(fixture)
    assert content_type.startswith("multipart/x-mixed-replace")
    assert "boundary=frame" not in content_type
    assert b"--nodegardenframe" in body


@pytest.mark.parametrize("mode,expected", [
    ("single_jpeg", "image/jpeg"),
    ("json", "application/json"),
    ("html", "text/html"),
])
def test_stream_can_answer_200_with_something_that_is_not_a_stream(mode, expected):
    # Each of these is a perfectly valid 200 and none is a live view. They are
    # what an <img> would render as a broken image with no explanation.
    with CameraFixture() as fixture:
        fixture.set_stream(mode)
        status, content_type, _body = read_stream(fixture)
    assert status == 200
    assert content_type == expected


def test_stream_bad_content_length_declares_more_than_it_sends():
    with CameraFixture() as fixture:
        fixture.set_stream("bad_content_length", frames=1)
        _status, _type, body = read_stream(fixture)
    declared = int(body.split(b"Content-Length: ")[1].split(b"\r\n")[0])
    payload = body.split(b"\r\n\r\n", 1)[1]
    assert declared > len(payload.replace(b"--frame--\r\n", b"").rstrip(b"\r\n"))


def test_stream_abrupt_disconnect_ends_mid_part():
    with CameraFixture() as fixture:
        fixture.set_stream("abrupt_disconnect", frames=5)
        host, port = fixture.address
        with urlopen(f"http://{host}:{port}/stream", timeout=5) as response:
            try:
                body = response.read()
            except (IncompleteRead, ConnectionError) as error:
                body = getattr(error, "partial", b"")
    # The first frame arrived whole; the stream then died without a closing
    # boundary, which is what a node losing power looks like.
    assert b"NodeGarden capture frame 1" in body
    assert not body.endswith(b"--frame--\r\n")


def test_stream_observes_a_client_that_leaves():
    # The observation the whole disconnect-propagation contract rests on: it can
    # only increase because something really closed the connection.
    with CameraFixture() as fixture:
        fixture.set_stream("valid", frames=2000, frame_interval=0.005)
        host, port = fixture.address
        response = urlopen(f"http://{host}:{port}/stream", timeout=5)
        response.read(64)
        assert fixture.wait_for_stream()
        response.close()

        assert fixture.wait_for_disconnect(1, timeout=5)
        assert fixture.stream_open == 0
        assert fixture.stream_completed == 0, "it did not finish, it was cut off"


def test_stream_startup_timeout_sends_no_headers():
    import socket as _socket
    with CameraFixture() as fixture:
        fixture.set_stream("startup_timeout", stall_seconds=5)
        host, port = fixture.address
        with pytest.raises((TimeoutError, _socket.timeout, OSError)):
            with urlopen(f"http://{host}:{port}/stream", timeout=0.4) as response:
                response.read(1)


def test_stream_requests_are_counted_for_every_viewer():
    with CameraFixture() as fixture:
        fixture.set_stream("valid", frames=1)
        read_stream(fixture)
        read_stream(fixture)
        assert fixture.stream_requests == 2


def test_capture_and_stream_share_one_fixture():
    # One camera node is one HTTP service. A separate stream fake could drift
    # from the capture fake's idea of what a node is.
    with CameraFixture() as fixture:
        fixture.register("0badf00d:1")
        fixture.set_stream("valid", frames=1)
        host, port = fixture.address
        with urlopen(f"http://{host}:{port}/capture?capture_id=0badf00d:1", timeout=5) as r:
            assert r.headers["Content-Type"] == "image/jpeg"
            assert r.read().startswith(b"\xff\xd8")
        status, content_type, _body = read_stream(fixture)
        assert status == 200 and content_type.startswith("multipart/")

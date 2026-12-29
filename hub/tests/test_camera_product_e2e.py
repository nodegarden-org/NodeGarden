"""WIRED CAMERA PASS 3 — the camera-only product flow, end to end.

One test walks the whole thing with real code on both sides: a simulated
ESP32-CAM announcing itself, the Hub's onboarding validation and config
command, the node's ACK, the provisioned runtime status, a scheduled snapshot
pulled and stored, a live view opened and closed, and a settings change.

The MQTT round trip is BRIDGED rather than hand-fed: what the Hub publishes is
delivered to the node and vice versa, so neither side is handed a message the
other did not actually send. Hand-feeding is how a simulator ends up proving
the test's idea of the protocol instead of the product's.

HARDWARE-PENDING throughout: the fixture fabricates bytes. Nothing here says
anything about an OV2640, a frame rate, or PSRAM.
"""

from __future__ import annotations

import json
import sys
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "nodesim"))

from nodesim.camera_fixture import CameraFixture  # noqa: E402
from nodesim.node import SimulatedNode  # noqa: E402
from nodesim.scenario import BrokerConfig, load_scenario  # noqa: E402

from nodegarden.camera import api as camera_api  # noqa: E402
from nodegarden.camera.api import router as camera_router  # noqa: E402
from nodegarden.camera.image_fetcher import ImageFetcher  # noqa: E402
from nodegarden.camera.notification_handler import CameraNotificationHandler  # noqa: E402
from nodegarden.camera.stream import (  # noqa: E402
    CameraStreamProxy,
    LiveTargetPolicy,
    UpstreamTarget,
)
from nodegarden.commands.ack_handler import AckHandler  # noqa: E402
from nodegarden.commands.delivery import DeliveryEngine  # noqa: E402
from nodegarden.db.sqlite import SQLiteManager  # noqa: E402
from nodegarden.ingestion.runtime_status_handler import RuntimeStatusHandler  # noqa: E402
from nodegarden.init.migrate import run_migrations  # noqa: E402
from nodegarden.init.seed import run_seed  # noqa: E402
from nodegarden.api.nodes import router as nodes_router  # noqa: E402
from nodegarden.onboarding.api import router as onboarding_router  # noqa: E402
from nodegarden.onboarding.discovery_handler import DiscoveryHandler  # noqa: E402
from test_journal_api import ASGITestClient  # noqa: E402


NOW = datetime(2026, 8, 19, 12, 0, tzinfo=timezone.utc)
SCENARIO = ROOT / "tools" / "nodesim" / "scenarios" / "camera_onboarding.json"


class RecordingWS:
    def __init__(self):
        self.events = []

    def broadcast_sync(self, channel, event, payload):
        self.events.append((channel, event, payload))

    def names(self):
        return [event for _channel, event, _payload in self.events]


class Bridge:
    """Routes MQTT between the Hub's handlers and the simulated node.

    Both sides publish into their own fake client; this carries each message to
    whoever subscribed to that topic on the other side. It is the only piece of
    test scaffolding in the flow, and it deliberately does no interpreting: a
    payload the Hub would refuse is a payload the node really sent.

    Hub-to-node messages are QUEUED rather than delivered inline. Delivering
    them inline made the node's ACK arrive inside the Hub's own publish call —
    before the Hub had finished recording the command as sent — so the ACK was
    correctly ignored as answering a command that had not gone out yet. A real
    broker is asynchronous, and a bridge that is not invents a race the product
    does not have.
    """

    def __init__(self):
        self.hub_handlers = []
        self.node = None
        self.hub_published = []
        self.node_published = []
        self._to_node = []

    # -- the Hub's MQTT client ------------------------------------------
    #: The delivery engine refuses to send while the broker is down, which is
    #: correct and is not what these tests are about.
    is_connected = True

    def username_pw_set(self, *args, **kwargs):
        pass

    def connect(self, *args, **kwargs):
        pass

    def loop_start(self):
        pass

    def subscribe(self, topic, qos=0):
        pass

    def publish(self, topic, payload, qos=0, retain=False):
        self.hub_published.append((topic, payload))
        data = payload if isinstance(payload, bytes) else str(payload).encode()
        self._to_node.append((topic, data))
        return SimpleNamespace(rc=0)

    def pump(self) -> int:
        """Deliver everything the Hub has published to the node.

        Returns how many messages moved, so a test can assert that something
        actually crossed rather than that nothing went wrong.
        """
        moved = 0
        while self._to_node:
            topic, data = self._to_node.pop(0)
            if self.node is not None:
                self.node.client.deliver(topic, data)
                moved += 1
        return moved

    # -- the node's MQTT client ------------------------------------------
    def node_client(self):
        bridge = self

        class NodeClient:
            def __init__(self):
                self.on_connect = None
                self.on_disconnect = None
                self.on_message = None
                self.published = []
                self.subscriptions = []

            def username_pw_set(self, *args, **kwargs):
                pass

            def connect(self, host, port, keepalive):
                if self.on_connect:
                    self.on_connect(self, None, {}, 0)

            def disconnect(self):
                pass

            def loop_start(self):
                pass

            def loop_stop(self):
                pass

            def subscribe(self, topic, qos=0):
                self.subscriptions.append((topic, qos))

            def unsubscribe(self, topic):
                self.subscriptions = [
                    item for item in self.subscriptions if item[0] != topic
                ]

            def publish(self, topic, payload, qos=0, retain=False):
                self.published.append((topic, payload, qos, retain))
                bridge.node_published.append((topic, payload))
                data = payload if isinstance(payload, bytes) else str(payload).encode()
                for handler in bridge.hub_handlers:
                    handler(topic, data)
                return SimpleNamespace(rc=0)

            def deliver(self, topic, payload):
                message = SimpleNamespace(topic=topic, payload=payload)
                if self.on_message:
                    self.on_message(self, None, message)

        return NodeClient()


def _message(topic: str, payload: bytes):
    return SimpleNamespace(topic=topic, payload=payload)


@pytest.fixture
def stack(tmp_path):
    db_path = str(tmp_path / "product.db")
    run_migrations(db_path)
    run_seed(db_path)
    db = SQLiteManager(db_path)
    conn = db.get_connection()
    now = "2026-08-19T12:00:00Z"
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Bench', NULL, 0, ?, ?)", (now, now)
    )

    ws = RecordingWS()
    bridge = Bridge()

    discovery = DiscoveryHandler(db, ws)
    runtime = RuntimeStatusHandler(db, ws)
    acks = AckHandler(db, ws)

    def route(topic: str, payload: bytes):
        # Exactly the Hub's own dispatch: each handler ignores what is not its
        # topic, which is why an unprovisioned announcement cannot be mistaken
        # for provisioned runtime status.
        discovery._process(topic, payload)
        runtime._process(topic, payload)
        acks.handle_message(None, None, _message(topic, payload))

    bridge.hub_handlers.append(route)

    spec = load_scenario(str(SCENARIO)).nodes[0]
    node = SimulatedNode(
        spec, BrokerConfig(), mqtt_client=bridge.node_client(),
        clock=lambda: 1787140800,
    )
    bridge.node = node

    delivery = DeliveryEngine(db, bridge, ws)

    return SimpleNamespace(
        db=db, conn=conn, ws=ws, node=node, bridge=bridge,
        delivery=delivery, snapshots=tmp_path / "snapshots", node_id=spec.node_id,
    )


def _app(stack):
    @asynccontextmanager
    async def lifespan(app):
        yield

    app = FastAPI(lifespan=lifespan)
    app.include_router(onboarding_router)
    app.include_router(nodes_router)
    app.include_router(camera_router)
    from nodegarden.api import deps
    app.dependency_overrides[deps.get_db] = lambda: stack.db
    app.dependency_overrides[camera_api.get_db] = lambda: stack.db
    return app


CAMERA_CONFIG = {
    "power_policy": "wired",
    "devices": {},
    "intervals": {},
    "camera": {
        "snapshot_interval": 900,
        "snapshot_resolution": "svga",
        "stream_resolution": "vga",
        "storage_mode": "hub",
    },
}


def test_camera_only_node_goes_from_discovery_to_live_view(stack, monkeypatch):
    node_id = stack.node_id
    conn = stack.conn

    # ── 1. Discovery ──────────────────────────────────────────────────
    # The node announces itself. No sensors, no `camera_module` flag: a board
    # id and a camera runtime state, which is all the firmware publishes.
    stack.node.connect()

    row = conn.execute(
        "SELECT board_profile_id, has_camera, provisioning_state FROM nodes "
        "WHERE node_id = ?", (node_id,)
    ).fetchone()
    assert row["board_profile_id"] == "bp_esp32cam"
    assert row["provisioning_state"] == "discovered"
    # The legacy flag is false for a real camera node. Recorded, not fixed:
    # this is exactly why nothing operational may read it.
    assert bool(row["has_camera"]) is False

    runtime_row = conn.execute(
        "SELECT camera_state, camera_sensor FROM node_runtime_state WHERE node_id = ?",
        (node_id,),
    ).fetchone()
    assert runtime_row["camera_state"] == "ready"
    assert runtime_row["camera_sensor"] == "OV2640"

    with ASGITestClient(_app(stack)) as client:
        discovered = client.get("/api/nodes/discovered").json()["items"]
        entry = next(item for item in discovered if item["node_id"] == node_id)
        # All three truths, side by side, disagreeing where they should.
        assert entry["camera_capable"] is True
        assert entry["camera_state"] == "ready"
        assert entry["has_camera"] is False

        # ── 2. Name and assignment ────────────────────────────────────
        # The same two answers every node gives, camera or not. A node with no
        # garden cannot be promoted — a general rule, not a camera one. The
        # camera-only path shortens the wizard; it does not skip it.
        named = client.patch(
            f"/api/nodes/{node_id}",
            json={"name": "Bench Camera", "garden_id": "g1"},
        )
        assert named.status_code == 200, named.text

        # ── 3. Camera-only apply ──────────────────────────────────────
        # Zero measurements, a camera object, and the ordinary config route.
        validation = client.post(
            f"/api/nodes/{node_id}/config/validate", json=CAMERA_CONFIG
        ).json()
        assert validation["valid"] is True, validation["errors"]

        pushed = client.post(f"/api/nodes/{node_id}/config", json=CAMERA_CONFIG)
        assert pushed.status_code in (200, 201), pushed.text

    command = conn.execute(
        "SELECT command_id, cmd_type, config_version, delivery_status "
        "FROM node_commands WHERE node_id = ?", (node_id,)
    ).fetchone()
    assert command["cmd_type"] == "config", "the ordinary config command, not a camera one"

    # ── 3. Delivery and ACK ───────────────────────────────────────────
    # Real delivery, real node, real ACK: the node applies the config it was
    # actually sent and answers on its own topic.
    stack.delivery._deliver_pending()
    assert stack.bridge.pump() == 1, "the config command reached the node"

    applied = conn.execute(
        "SELECT last_applied_config_version, sync_status FROM node_config_state "
        "WHERE node_id = ?", (node_id,)
    ).fetchone()
    assert applied["last_applied_config_version"] == command["config_version"]
    assert applied["sync_status"] == "in_sync"

    state = conn.execute(
        "SELECT provisioning_state FROM nodes WHERE node_id = ?", (node_id,)
    ).fetchone()
    assert state["provisioning_state"] == "provisioned"
    assert stack.node.provisioned is True

    # The node kept its camera config, and nothing invented a device for it.
    assert stack.node.spec.config["devices"] == {}
    assert stack.node.spec.config["camera"]["snapshot_resolution"] == "svga"

    # ── 4. Provisioned runtime status ─────────────────────────────────
    stack.node.publish_runtime_status()
    runtime_row = conn.execute(
        "SELECT camera_state, ip FROM node_runtime_state WHERE node_id = ?",
        (node_id,),
    ).fetchone()
    assert runtime_row["camera_state"] == "ready"
    assert runtime_row["ip"] == "192.168.8.44"

    generation = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id = ?", (node_id,)
    ).fetchone()[0]

    with CameraFixture() as fixture:
        host, port = fixture.address
        conn.execute(
            "UPDATE node_runtime_state SET connectivity_status = 'online' "
            "WHERE node_id = ?", (node_id,)
        )

        # ── 5. A scheduled snapshot, pulled and stored ────────────────
        capture_id = "0badf00d:1"
        fixture.register(capture_id)
        fetcher = ImageFetcher(
            stack.db, None, str(stack.snapshots), stack.ws,
            camera_port=port,
            address_validator=lambda accepted: host,
            retry_delays=(0.0,),
        )
        stack.node.emit_camera(capture_id)
        camera_message = [
            item for item in stack.bridge.node_published
            if item[0].endswith("/camera")
        ][-1]
        CameraNotificationHandler(
            stack.db, fetcher, now_fn=lambda: NOW
        )._process(camera_message[0], camera_message[1].encode())
        fetcher.shutdown()

        snapshot = conn.execute(
            "SELECT fetch_status, capture_id, file_path FROM camera_snapshots "
            "WHERE node_id = ?", (node_id,)
        ).fetchone()
        assert snapshot["fetch_status"] == "stored"
        assert snapshot["capture_id"] == capture_id
        assert Path(snapshot["file_path"]).exists()
        assert "snapshot_available" in stack.ws.names()

        # ── 6. Live view ──────────────────────────────────────────────
        monkeypatch.setattr(
            camera_api, "STREAM_TARGET_POLICY",
            LiveTargetPolicy(port=port, address_validator=lambda _a: host),
        )
        camera_api.STREAM_LEASES._held.clear()
        fixture.set_stream("valid", frames=4)

        with ASGITestClient(_app(stack)) as client:
            available = client.get(f"/api/nodes/{node_id}/camera/live").json()
            assert available["available"] is True

            from urllib.request import urlopen
            with urlopen(
                f"http://127.0.0.1:{client.port}/api/nodes/{node_id}/camera/stream",
                timeout=10,
            ) as response:
                assert response.status == 200
                assert response.headers["Content-Type"].startswith(
                    "multipart/x-mixed-replace; boundary=frame"
                )
                body = response.read()

            assert body.count(b"--frame\r\n") == 4
            assert b"NodeGarden capture frame 1" in body
            assert b"NodeGarden capture frame 4" in body
            # The lease came back, so the next viewer is not locked out.
            assert not camera_api.STREAM_LEASES.held(node_id)
            assert client.get(f"/api/nodes/{node_id}/camera/live").json()["available"]

            # ── 7. The stored snapshot survived the live view ─────────
            history = client.get(f"/api/nodes/{node_id}/camera/snapshots").json()
            assert len(history["items"]) == 1
            assert history["items"][0]["fetch_status"] == "stored"

            # ── 8. A settings change, through the ordinary lifecycle ──
            updated = dict(CAMERA_CONFIG)
            updated["camera"] = {
                **CAMERA_CONFIG["camera"],
                "snapshot_interval": 1800,
                "snapshot_resolution": "vga",
            }
            changed = client.post(f"/api/nodes/{node_id}/config", json=updated)
            assert changed.status_code in (200, 201), changed.text

    revisions = conn.execute(
        "SELECT config_version, payload_json FROM node_config_revisions "
        "WHERE node_id = ? ORDER BY config_version", (node_id,)
    ).fetchall()
    assert len(revisions) == 2, "a settings change is a new revision, not an edit"
    latest = json.loads(revisions[-1]["payload_json"])
    assert latest["camera"]["snapshot_interval"] == 1800
    assert latest["camera"]["snapshot_resolution"] == "vga"
    assert latest["devices"] == {}, "a camera-only node stays camera-only"

    commands = conn.execute(
        "SELECT cmd_type FROM node_commands WHERE node_id = ?", (node_id,)
    ).fetchall()
    # Two ordinary config commands. No camera command type was invented, and no
    # camera provisioning state or generation exists.
    assert [row["cmd_type"] for row in commands] == ["config", "config"]
    assert conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id = ?", (node_id,)
    ).fetchone()[0] == generation, "settings did not start a new generation"


def test_a_failed_camera_keeps_its_node_and_its_history(stack, monkeypatch):
    """Camera failure is not node failure, and it does not erase the past."""
    node_id = stack.node_id
    conn = stack.conn
    stack.node.connect()

    with ASGITestClient(_app(stack)) as client:
        client.patch(
            f"/api/nodes/{node_id}",
            json={"name": "Bench Camera", "garden_id": "g1"},
        )
        client.post(f"/api/nodes/{node_id}/config", json=CAMERA_CONFIG)
    stack.delivery._deliver_pending()
    stack.bridge.pump()
    stack.node.publish_runtime_status()
    conn.execute(
        "UPDATE node_runtime_state SET connectivity_status = 'online' "
        "WHERE node_id = ?", (node_id,)
    )

    with CameraFixture() as fixture:
        host, port = fixture.address
        capture_id = "0badf00d:1"
        fixture.register(capture_id)
        fetcher = ImageFetcher(
            stack.db, None, str(stack.snapshots), stack.ws,
            camera_port=port, address_validator=lambda a: host, retry_delays=(0.0,),
        )
        stack.node.emit_camera(capture_id)
        message = [
            item for item in stack.bridge.node_published if item[0].endswith("/camera")
        ][-1]
        CameraNotificationHandler(
            stack.db, fetcher, now_fn=lambda: NOW
        )._process(message[0], message[1].encode())
        fetcher.shutdown()

    # The camera stops answering. The node keeps talking.
    stack.node.set_camera_state("failed", failure_code="sensor_not_detected")

    runtime_row = conn.execute(
        "SELECT camera_state, camera_failure_code, connectivity_status "
        "FROM node_runtime_state WHERE node_id = ?", (node_id,)
    ).fetchone()
    assert runtime_row["camera_state"] == "failed"
    assert runtime_row["camera_failure_code"] == "sensor_not_detected"
    # Camera failure never marks the node offline.
    assert runtime_row["connectivity_status"] != "offline"
    assert "camera_state_changed" in stack.ws.names()

    with ASGITestClient(_app(stack)) as client:
        # Live is refused, with a reason about the camera.
        live = client.get(f"/api/nodes/{node_id}/camera/live").json()
        assert live["available"] is False
        assert live["reason"] == "camera_not_ready"
        assert client.get(f"/api/nodes/{node_id}/camera/stream").status_code == 503

        # And the pictures it already took are still there.
        history = client.get(f"/api/nodes/{node_id}/camera/snapshots").json()
        assert len(history["items"]) == 1
        assert history["items"][0]["fetch_status"] == "stored"
        assert client.get(f"/api/nodes/{node_id}/camera/storage").status_code == 200

    # Then it comes back, with no reinstall, no new generation, no page reload.
    stack.node.set_camera_state("ready")
    with ASGITestClient(_app(stack)) as client:
        assert client.get(f"/api/nodes/{node_id}/camera/live").json()["reason"] in (
            None, "node_unreachable",
        )
    assert conn.execute(
        "SELECT camera_state FROM node_runtime_state WHERE node_id = ?", (node_id,)
    ).fetchone()[0] == "ready"


def _provision_and_ready(stack, monkeypatch=None):
    """Walk a camera node to provisioned + ready + online through real paths.

    Same route the Pass-3 flow takes -- discovery, naming, camera-only config,
    real delivery, real ACK, provisioned runtime status -- so the manual
    capture below starts from earned state rather than inserted state.
    """
    node_id = stack.node_id
    conn = stack.conn
    stack.node.connect()

    with ASGITestClient(_app(stack)) as client:
        named = client.patch(
            f"/api/nodes/{node_id}",
            json={"name": "Bench Camera", "garden_id": "g1"},
        )
        assert named.status_code == 200, named.text
        pushed = client.post(f"/api/nodes/{node_id}/config", json=CAMERA_CONFIG)
        assert pushed.status_code in (200, 201), pushed.text

    stack.delivery._deliver_pending()
    assert stack.bridge.pump() == 1
    assert conn.execute(
        "SELECT provisioning_state FROM nodes WHERE node_id=?", (node_id,)
    ).fetchone()[0] == "provisioned"

    stack.node.publish_runtime_status()
    conn.execute(
        "UPDATE node_runtime_state SET connectivity_status='online' "
        "WHERE node_id=?", (node_id,)
    )
    return conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id=?", (node_id,)
    ).fetchone()[0]


def _last_camera_event(stack):
    return [
        item for item in stack.bridge.node_published if item[0].endswith("/camera")
    ][-1]


def test_manual_snapshot_walks_the_whole_product_path(stack, monkeypatch):
    """Take snapshot -> command -> ACK -> event -> fetch -> stored -> REST.

    The load-bearing claim is the SEPARATION: the node's ``captured`` Ack means
    a frame exists on the node, and nothing more. Storage is a later, separate
    fact that only the Hub can assert. A product that reported success at Ack
    time would show the user a saved snapshot that does not exist, so the Ack
    is observed here while the snapshot table is still empty.
    """
    node_id = stack.node_id
    conn = stack.conn
    generation = _provision_and_ready(stack)

    with CameraFixture() as fixture:
        host, port = fixture.address

        with ASGITestClient(_app(stack)) as client:
            # ── 1. The product action ─────────────────────────────────
            accepted = client.post(f"/api/nodes/{node_id}/camera/snapshots")
            assert accepted.status_code == 202, accepted.text
            command = accepted.json()
            assert command["cmd_type"] == "camera_capture"
            assert command["delivery_status"] == "pending"

            # A durable, current-generation command -- not a fire-and-forget.
            row = conn.execute(
                "SELECT cmd_type, generation_id, delivery_status FROM node_commands "
                "WHERE command_id=?", (command["command_id"],)
            ).fetchone()
            assert row["cmd_type"] == "camera_capture"
            assert row["generation_id"] == generation

            # ── 2. Delivery and execution on the node ─────────────────
            stack.delivery._deliver_pending()
            assert stack.bridge.pump() >= 1, "the capture command reached the node"

            # ── 3. The Ack says captured, and carries the identity ────
            acked = conn.execute(
                "SELECT delivery_status, ack_status, ack_payload_json "
                "FROM node_commands WHERE command_id=?", (command["command_id"],)
            ).fetchone()
            assert acked["ack_status"] == "captured"
            assert acked["delivery_status"] == "completed"
            # The node owns capture identity; the Hub correlates on what it
            # was told rather than on an id it chose for the node.
            capture_id = json.loads(acked["ack_payload_json"])["capture_id"]
            assert capture_id
            fixture.register(capture_id)

            # ── 4. ACK IS NOT STORED SUCCESS ──────────────────────────
            # The frame is on the node. The Hub has fetched nothing yet, so
            # there is no snapshot to show and the product must not claim one.
            assert conn.execute(
                "SELECT COUNT(*) FROM camera_snapshots WHERE node_id=?", (node_id,)
            ).fetchone()[0] == 0
            assert "snapshot_available" not in stack.ws.names()
            assert client.get(
                f"/api/nodes/{node_id}/camera/snapshots"
            ).json()["items"] == []

            # ── 5. The Camera event, then the real fetch ──────────────
            fetcher = ImageFetcher(
                stack.db, None, str(stack.snapshots), stack.ws,
                camera_port=port, address_validator=lambda _a: host,
                retry_delays=(0.0,),
            )
            topic, payload = _last_camera_event(stack)
            event = json.loads(payload)
            assert event["trigger_type"] == "manual"
            assert event["capture_id"] == capture_id, (
                "the Ack and the Camera event describe one capture"
            )
            CameraNotificationHandler(
                stack.db, fetcher, now_fn=lambda: NOW
            )._process(topic, payload.encode())
            fetcher.shutdown()

            # ── 6. Stored, over a real socket, as a manual snapshot ───
            snapshot = conn.execute(
                "SELECT snapshot_id, fetch_status, capture_id, trigger_type, "
                "file_path FROM camera_snapshots WHERE node_id=?", (node_id,)
            ).fetchone()
            assert snapshot["fetch_status"] == "stored"
            assert snapshot["capture_id"] == capture_id
            assert snapshot["trigger_type"] == "manual"
            assert Path(snapshot["file_path"]).exists()
            assert fixture.request_count(capture_id) == 1
            assert "snapshot_available" in stack.ws.names()

            # ── 7. The frontend can now see and fetch the image ───────
            listed = client.get(f"/api/nodes/{node_id}/camera/snapshots").json()
            assert len(listed["items"]) == 1
            assert listed["items"][0]["trigger_type"] == "manual"
            # Binary, so read it off the socket rather than through the
            # JSON-shaped test response.
            from urllib.request import urlopen
            with urlopen(
                f"http://127.0.0.1:{client.port}/api/nodes/{node_id}"
                f"/camera/snapshots/{snapshot['snapshot_id']}/image",
                timeout=10,
            ) as image:
                assert image.status == 200
                assert image.headers["Content-Type"] == "image/jpeg"
                data = image.read()
            assert data[:2] == b"\xff\xd8", "a real JPEG reached the browser"
            assert data == Path(snapshot["file_path"]).read_bytes()


def test_manual_snapshot_is_refused_while_a_live_view_owns_the_camera(
    stack, monkeypatch
):
    """One Camera, one owner: Live wins, and the refusal is honest.

    No hidden queued capture may survive the refusal -- a snapshot that
    appeared minutes later, unrequested, would be worse than the refusal.
    """
    node_id = stack.node_id
    _provision_and_ready(stack)

    with CameraFixture() as fixture:
        host, port = fixture.address
        monkeypatch.setattr(
            camera_api, "STREAM_TARGET_POLICY",
            LiveTargetPolicy(port=port, address_validator=lambda _a: host),
        )
        camera_api.STREAM_LEASES._held.clear()
        fixture.set_stream("valid", frames=200, frame_interval=0.02)

        with ASGITestClient(_app(stack)) as client:
            proxy = CameraStreamProxy(
                node_id, UpstreamTarget(ip=host, port=port),
                camera_api.STREAM_LEASES,
            )
            proxy.open()
            try:
                assert camera_api.STREAM_LEASES.held(node_id)
                refused = client.post(f"/api/nodes/{node_id}/camera/snapshots")
                assert refused.status_code == 409
                assert refused.json()["detail"]["error"] == "camera_busy"
            finally:
                proxy.close()

            # Nothing was queued behind the live view.
            assert stack.conn.execute(
                "SELECT COUNT(*) FROM node_commands WHERE node_id=? "
                "AND cmd_type='camera_capture'", (node_id,)
            ).fetchone()[0] == 0

            # ── And it works again the moment Live lets go ────────────
            assert not camera_api.STREAM_LEASES.held(node_id)
            accepted = client.post(f"/api/nodes/{node_id}/camera/snapshots")
            assert accepted.status_code == 202, accepted.text


def test_a_second_manual_request_is_refused_while_one_is_in_flight(stack):
    """One active capture per Node, enforced by the database, not by hope."""
    node_id = stack.node_id
    _provision_and_ready(stack)

    with ASGITestClient(_app(stack)) as client:
        first = client.post(f"/api/nodes/{node_id}/camera/snapshots")
        assert first.status_code == 202
        second = client.post(f"/api/nodes/{node_id}/camera/snapshots")
        assert second.status_code == 409
        detail = second.json()["detail"]
        assert detail["error"] == "camera_busy"
        # The refusal names the request already running rather than being vague.
        assert detail["command_id"] == first.json()["command_id"]

    assert stack.conn.execute(
        "SELECT COUNT(*) FROM node_commands WHERE node_id=? "
        "AND cmd_type='camera_capture'", (node_id,)
    ).fetchone()[0] == 1

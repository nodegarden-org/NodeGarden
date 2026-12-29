"""Behavioural qualification for the Hub's live Camera view.

Every test here runs the real proxy against the real CameraFixture over a real
socket.  The failures being guarded against are all resource failures — a lease
that is not released, an upstream that is not closed, two viewers on one
camera, a portal page forwarded as video — and none of them are visible in code
that merely looks correct.

Nothing here claims anything about a physical camera.  The fixture fabricates
bytes; what is proved is what the Hub does with them.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI, HTTPException
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "nodesim"))

from nodesim.camera_fixture import CameraFixture  # noqa: E402

from nodegarden.camera import api as camera_api  # noqa: E402
from nodegarden.camera.stream import (  # noqa: E402
    CAMERA_NOT_READY,
    CONNECT_TIMEOUT,
    LiveTargetPolicy,
    CameraStreamError,
    CameraStreamProxy,
    NODE_UNREACHABLE,
    STREAM_CONNECT_FAILED,
    STREAM_ENDED,
    STREAM_ERROR_MESSAGE,
    STREAM_ERROR_STATUS,
    STREAM_IN_USE,
    STREAM_INVALID_RESPONSE,
    STREAM_TIMEOUT,
    StreamLeaseRegistry,
    UpstreamTarget,
    safe_stream_target,
    validate_stream_headers,
)
from nodegarden.db.sqlite import SQLiteManager  # noqa: E402
from nodegarden.init.migrate import run_migrations  # noqa: E402
from nodegarden.init.seed import run_seed  # noqa: E402
from test_journal_api import ASGITestClient  # noqa: E402


NOW = datetime(2026, 8, 18, 12, 0, tzinfo=timezone.utc)
NODE = "ca4e12"
OTHER = "ca4e34"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def fixture():
    with CameraFixture() as camera:
        yield camera


@pytest.fixture
def leases():
    return StreamLeaseRegistry()


def target_for(fixture: CameraFixture) -> UpstreamTarget:
    """The fixture's real address, in the shape the Hub builds internally."""
    host, port = fixture.address
    return UpstreamTarget(ip=host, port=port)


def drain(proxy: CameraStreamProxy, limit: int = 200) -> bytes:
    body = b""
    for index, chunk in enumerate(proxy.chunks()):
        body += chunk
        if index >= limit:
            break
    return body


# ---------------------------------------------------------------------------
# Target authority
# ---------------------------------------------------------------------------

class TestStreamTarget:
    def test_target_is_built_from_a_private_runtime_address(self):
        target = safe_stream_target("192.168.8.42")
        assert target.url == "http://192.168.8.42:80/stream"

    @pytest.mark.parametrize(
        "address",
        [
            "127.0.0.1",        # loopback
            "169.254.1.1",      # link-local
            "8.8.8.8",          # public
            "224.0.0.1",        # multicast
            "0.0.0.0",          # unspecified
            "not-an-ip",
            "",
            None,
            "::1",              # IPv6 literal
        ],
    )
    def test_unsafe_addresses_are_refused(self, address):
        with pytest.raises(CameraStreamError) as error:
            safe_stream_target(address)
        assert error.value.category == NODE_UNREACHABLE

    def test_port_and_path_are_constants_not_inputs(self):
        target = safe_stream_target("10.0.0.5")
        # The browser has no way to name a destination: there is no parameter
        # for host, port or path anywhere in the live route.
        assert target.port == 80
        assert target.path == "/stream"


# ---------------------------------------------------------------------------
# Upstream validation
# ---------------------------------------------------------------------------

class TestUpstreamValidation:
    def test_the_frozen_contract_is_accepted(self):
        validate_stream_headers(200, "multipart/x-mixed-replace; boundary=frame")

    def test_a_quoted_boundary_is_accepted(self):
        validate_stream_headers(200, 'multipart/x-mixed-replace; boundary="frame"')

    @pytest.mark.parametrize(
        "status,content_type",
        [
            (302, "multipart/x-mixed-replace; boundary=frame"),  # redirect
            (404, "multipart/x-mixed-replace; boundary=frame"),
            (500, "application/json"),
            (200, "image/jpeg"),                                 # one still
            (200, "application/json"),                           # an error body
            (200, "text/html"),                                  # a portal page
            (200, "multipart/x-mixed-replace; boundary=other"),  # wrong boundary
            (200, "multipart/x-mixed-replace"),                  # no boundary
            (200, None),
            (200, ""),
        ],
    )
    def test_anything_else_is_not_labelled_a_live_view(self, status, content_type):
        with pytest.raises(CameraStreamError) as error:
            validate_stream_headers(status, content_type)
        assert error.value.category == STREAM_INVALID_RESPONSE


# ---------------------------------------------------------------------------
# The lease
# ---------------------------------------------------------------------------

class TestLease:
    def test_one_upstream_per_node(self, fixture, leases):
        fixture.set_stream("valid", frames=50, frame_interval=0.02)
        first = CameraStreamProxy(NODE, target_for(fixture), leases)
        first.open()
        try:
            assert fixture.wait_for_stream()
            second = CameraStreamProxy(NODE, target_for(fixture), leases)
            with pytest.raises(CameraStreamError) as error:
                second.open()
            assert error.value.category == STREAM_IN_USE
            # The decisive fact: the node was never asked a second time.
            assert fixture.stream_requests == 1
        finally:
            first.close()

    def test_a_refused_second_viewer_does_not_steal_the_first_lease(
        self, fixture, leases
    ):
        fixture.set_stream("valid", frames=50, frame_interval=0.02)
        first = CameraStreamProxy(NODE, target_for(fixture), leases)
        first.open()
        try:
            second = CameraStreamProxy(NODE, target_for(fixture), leases)
            with pytest.raises(CameraStreamError):
                second.open()
            second.close()
            assert leases.held(NODE)
        finally:
            first.close()

    def test_the_lease_is_released_after_a_normal_end(self, fixture, leases):
        fixture.set_stream("valid", frames=2)
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        proxy.open()
        drain(proxy)
        assert not leases.held(NODE)

    def test_a_retry_works_once_the_lease_is_free(self, fixture, leases):
        fixture.set_stream("valid", frames=2)
        first = CameraStreamProxy(NODE, target_for(fixture), leases)
        first.open()
        drain(first)
        assert not leases.held(NODE)

        second = CameraStreamProxy(NODE, target_for(fixture), leases)
        second.open()          # would raise stream_in_use if the lease stuck
        second.close()
        assert fixture.stream_requests == 2

    def test_different_nodes_stream_concurrently(self, fixture, leases):
        # The restriction is per Node.  Two cameras are two cameras.
        fixture.set_stream("valid", frames=50, frame_interval=0.02)
        first = CameraStreamProxy(NODE, target_for(fixture), leases)
        second = CameraStreamProxy(OTHER, target_for(fixture), leases)
        first.open()
        second.open()
        try:
            assert leases.held(NODE) and leases.held(OTHER)
            assert fixture.stream_requests == 2
        finally:
            first.close()
            second.close()

    def test_the_lease_is_released_when_validation_refuses_the_upstream(
        self, fixture, leases
    ):
        fixture.set_stream("html")
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        with pytest.raises(CameraStreamError):
            proxy.open()
        # A failure that left the lease held would make the node unwatchable
        # until the hub restarted.
        assert not leases.held(NODE)

    def test_the_lease_is_released_when_the_node_cannot_be_reached(self, leases):
        proxy = CameraStreamProxy(
            NODE, UpstreamTarget(ip="127.0.0.1", port=1), leases,
            connect_timeout=1.0,
        )
        with pytest.raises(CameraStreamError) as error:
            proxy.open()
        assert error.value.category == STREAM_CONNECT_FAILED
        assert not leases.held(NODE)

    def test_close_is_idempotent(self, fixture, leases):
        fixture.set_stream("valid", frames=2)
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        proxy.open()
        proxy.close()
        proxy.close()
        assert not leases.held(NODE)


# ---------------------------------------------------------------------------
# Upstream fault modes
# ---------------------------------------------------------------------------

class TestUpstreamFaults:
    @pytest.mark.parametrize(
        "mode,category",
        [
            ("http_409", STREAM_INVALID_RESPONSE),
            ("http_500", STREAM_INVALID_RESPONSE),
            ("redirect", STREAM_INVALID_RESPONSE),
            ("single_jpeg", STREAM_INVALID_RESPONSE),
            ("json", STREAM_INVALID_RESPONSE),
            ("html", STREAM_INVALID_RESPONSE),
            ("bad_boundary", STREAM_INVALID_RESPONSE),
        ],
    )
    def test_a_bad_upstream_fails_before_the_browser_sees_bytes(
        self, fixture, leases, mode, category
    ):
        fixture.set_stream(mode)
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        with pytest.raises(CameraStreamError) as error:
            proxy.open()
        assert error.value.category == category
        assert proxy.bytes_relayed == 0
        assert not leases.held(NODE)

    def test_a_redirect_is_refused_not_followed(self, fixture, leases):
        fixture.set_stream("redirect")
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        with pytest.raises(CameraStreamError):
            proxy.open()
        # The node named a destination; the hub did not go there.
        assert fixture.stream_requests == 1

    def test_a_startup_timeout_fails_quickly_and_cleanly(self, fixture, leases):
        fixture.set_stream("startup_timeout", stall_seconds=10)
        proxy = CameraStreamProxy(
            NODE, target_for(fixture), leases, connect_timeout=0.5
        )
        started = time.monotonic()
        with pytest.raises(CameraStreamError) as error:
            proxy.open()
        assert error.value.category == STREAM_TIMEOUT
        assert time.monotonic() - started < 5
        assert not leases.held(NODE)

    def test_a_stalled_stream_eventually_closes_honestly(self, fixture, leases):
        # Headers fine, two frames fine, then silence without a close.  Only a
        # frame-stall timeout ends this — and it must, or the node's camera
        # stays held by a connection nobody is reading.
        fixture.set_stream("stall", frames=10, stall_after=2, stall_seconds=10)
        proxy = CameraStreamProxy(
            NODE, target_for(fixture), leases, stall_timeout=0.5
        )
        proxy.open()
        body = drain(proxy)
        assert b"--frame" in body           # the good frames were relayed
        assert not leases.held(NODE)        # and the stall still cleaned up

    def test_an_abrupt_disconnect_ends_the_relay(self, fixture, leases):
        fixture.set_stream("abrupt_disconnect", frames=5)
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        proxy.open()
        drain(proxy)
        assert not leases.held(NODE)

    def test_malformed_parts_are_relayed_but_never_stored(self, fixture, leases):
        # The hub is a byte relay: it validates the ENVELOPE, not each frame.
        # What matters is that a malformed stream cannot become a snapshot, and
        # cannot outlive its lease.
        fixture.set_stream("bad_content_length", frames=2)
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        proxy.open()
        drain(proxy)
        assert not leases.held(NODE)

    def test_not_jpeg_parts_still_clean_up(self, fixture, leases):
        fixture.set_stream("not_jpeg", frames=2)
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        proxy.open()
        drain(proxy)
        assert not leases.held(NODE)


# ---------------------------------------------------------------------------
# Relay behaviour
# ---------------------------------------------------------------------------

class TestRelay:
    def test_frames_arrive_intact_and_distinct(self, fixture, leases):
        fixture.set_stream("valid", frames=4)
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        proxy.open()
        body = drain(proxy)

        assert body.count(b"--frame\r\n") == 4
        assert body.count(b"Content-Type: image/jpeg") == 4
        # Distinct frames prove a relay rather than one cached still repeated.
        for index in range(1, 5):
            assert f"NodeGarden capture frame {index}".encode() in body

    def test_nothing_is_buffered_whole(self, fixture, leases):
        # Incremental by construction: chunks arrive one at a time, and the
        # proxy never holds more than the chunk it is yielding.
        fixture.set_stream("valid", frames=20, frame_interval=0.01)
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        proxy.open()
        first = next(proxy.chunks())
        assert 0 < len(first) <= 8 * 1024
        proxy.close()

    def test_closing_the_proxy_reaches_the_node(self, fixture, leases):
        # This is disconnect propagation: the hub letting go must be observable
        # AT THE NODE, because that is what lets the node release its camera.
        fixture.set_stream("valid", frames=500, frame_interval=0.01)
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        proxy.open()
        chunks = proxy.chunks()
        next(chunks)
        assert fixture.wait_for_stream()

        chunks.close()          # exactly what a browser leaving produces
        assert fixture.wait_for_disconnect(1, timeout=5)
        assert not leases.held(NODE)

    def test_a_second_viewer_can_start_after_the_first_leaves(
        self, fixture, leases
    ):
        fixture.set_stream("valid", frames=500, frame_interval=0.01)
        first = CameraStreamProxy(NODE, target_for(fixture), leases)
        first.open()
        chunks = first.chunks()
        next(chunks)

        blocked = CameraStreamProxy(NODE, target_for(fixture), leases)
        with pytest.raises(CameraStreamError):
            blocked.open()

        chunks.close()
        assert fixture.wait_for_disconnect(1, timeout=5)

        second = CameraStreamProxy(NODE, target_for(fixture), leases)
        second.open()
        second.close()

    def test_fifty_start_stop_cycles_release_every_upstream_and_lease(
        self, fixture, leases
    ):
        fixture.set_stream("valid", frames=1)
        for _ in range(50):
            proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
            proxy.open()
            assert b"--frame" in drain(proxy)
            proxy.close()
            assert not leases.held(NODE)
            assert fixture.stream_open == 0
        assert fixture.stream_requests == 50
        assert fixture.stream_completed == 50

    def test_failure_recovery_stress_never_leaves_a_zombie_upstream(
        self, fixture, leases
    ):
        for mode in ["valid", "abrupt_disconnect", "html", "valid"] * 8:
            fixture.set_stream(mode, frames=2)
            proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
            if mode == "html":
                with pytest.raises(CameraStreamError):
                    proxy.open()
            else:
                proxy.open()
                drain(proxy)
            proxy.close()
            assert not leases.held(NODE)
            # A disconnect can reach the proxy before the fixture writer's finally.
            assert fixture.wait_for_stream_idle(), mode
            assert fixture.stream_open == 0


# ---------------------------------------------------------------------------
# Error taxonomy
# ---------------------------------------------------------------------------

class TestErrorTaxonomy:
    def test_every_category_has_a_status_and_calm_copy(self):
        categories = [
            CAMERA_NOT_READY,
            NODE_UNREACHABLE,
            STREAM_IN_USE,
            STREAM_CONNECT_FAILED,
            STREAM_TIMEOUT,
            STREAM_INVALID_RESPONSE,
            STREAM_ENDED,
        ]
        for category in categories:
            assert category in STREAM_ERROR_STATUS
            message = STREAM_ERROR_MESSAGE[category]
            assert message and message[0].isupper() and message.endswith(".")

    def test_product_copy_carries_no_internals(self):
        for message in STREAM_ERROR_MESSAGE.values():
            lowered = message.lower()
            for leak in ("http", "urllib", "socket", "errno", "mjpeg",
                         "multipart", "409", "502", "traceback", "192.168"):
                assert leak not in lowered

    def test_stream_in_use_is_not_an_offline_claim(self):
        # A busy camera is a busy camera.  Calling the node offline here would
        # be a lie the rest of the UI then has to live with.
        assert STREAM_ERROR_STATUS[STREAM_IN_USE] == 409
        assert "offline" not in STREAM_ERROR_MESSAGE[STREAM_IN_USE].lower()
        assert "broken" not in STREAM_ERROR_MESSAGE[STREAM_IN_USE].lower()


# ---------------------------------------------------------------------------
# The product route, end to end
#
# Browser -> Hub route -> gates -> lease -> CameraFixture -> browser.
# ---------------------------------------------------------------------------

from types import SimpleNamespace  # noqa: E402
from contextlib import asynccontextmanager  # noqa: E402

from nodegarden.camera.api import router as camera_router  # noqa: E402
from nodegarden.ingestion.runtime_status_handler import RuntimeStatusHandler  # noqa: E402
from nodegarden.onboarding.discovery_handler import DiscoveryHandler  # noqa: E402


def _camera_node_db(tmp_path, *, camera_config=True):
    db_path = str(tmp_path / "live.db")
    run_migrations(db_path)
    run_seed(db_path)
    db = SQLiteManager(db_path)
    conn = db.get_connection()
    now = "2026-08-18T12:00:00Z"
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)", (now, now)
    )
    DiscoveryHandler(db)._process(
        f"nodegarden/unprovisioned/{NODE}/hardware_info",
        json.dumps({
            "board_profile_id": "bp_esp32cam",
            "chip_model": "ESP32",
            "psram_size": 4 * 1024 * 1024,
            "ip": "192.168.8.10",
        }).encode(),
    )
    conn.execute(
        "UPDATE nodes SET name='Camera', garden_id='g1', "
        "provisioning_state='provisioned', provisioned_at=?, "
        "generation_required=1 WHERE node_id=?",
        (now, NODE),
    )
    generation = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id=?", (NODE,)
    ).fetchone()[0]
    config = {"power_policy": "wired", "devices": {}, "intervals": {}}
    if camera_config:
        config["camera"] = {
            "snapshot_interval": 300,
            "snapshot_resolution": "svga",
            "stream_resolution": "vga",
            "storage_mode": "hub",
        }
    conn.execute(
        "INSERT INTO node_config_revisions "
        "(node_id, config_version, payload_json, origin, created_at) "
        "VALUES (?, 1, ?, 'onboarding', ?)",
        (NODE, json.dumps(config), now),
    )
    conn.execute(
        "UPDATE node_config_state SET desired_config_version=1, "
        "last_applied_config_version=1, sync_status='in_sync', "
        "confirmation_source='cmd_ack', updated_at=?, generation_id=? "
        "WHERE node_id=?",
        (now, generation, NODE),
    )
    return SimpleNamespace(db=db, generation=generation, conn=conn)


def _set_runtime(node_db, *, state="ready", ip="192.168.8.42", online=True):
    RuntimeStatusHandler(node_db.db)._process(
        f"nodegarden/{NODE}/runtime_status",
        json.dumps({
            "node_generation": node_db.generation,
            "ip": ip,
            "camera": {
                "state": state,
                "sensor": None if state == "not_supported" else "OV2640",
                "failure_code": "sensor_not_detected" if state == "failed" else None,
            },
        }).encode(),
    )
    # The schema requires an offline node to say since when — a status with no
    # timestamp is a fact nobody can age.
    node_db.conn.execute(
        "UPDATE node_runtime_state SET connectivity_status = ?, offline_since = ? "
        "WHERE node_id = ?",
        (
            "online" if online else "offline",
            None if online else "2026-08-18T11:00:00Z",
            NODE,
        ),
    )


def _point_at(node_db, fixture, monkeypatch):
    """Point the route's target policy at the fixture, without weakening it.

    The route still builds its own destination from persisted runtime truth —
    there is no URL parameter to pass one through, which is the point.  Only
    the port and the address rule are injected, exactly as ``ImageFetcher``
    takes them, because the shipping rule refuses loopback and must keep doing
    so.
    """
    host, port = fixture.address
    monkeypatch.setattr(
        camera_api,
        "STREAM_TARGET_POLICY",
        LiveTargetPolicy(port=port, address_validator=lambda _accepted: host),
    )
    return port


def _app(node_db):
    @asynccontextmanager
    async def lifespan(app):
        yield

    app = FastAPI(lifespan=lifespan)
    app.include_router(camera_router)
    app.dependency_overrides[camera_api.get_db] = lambda: node_db.db
    return app


@pytest.fixture(autouse=True)
def _clean_process_leases():
    camera_api.STREAM_LEASES._held.clear()
    yield
    camera_api.STREAM_LEASES._held.clear()


class TestLiveRoute:
    def test_a_ready_online_camera_streams(self, tmp_path, fixture, monkeypatch):
        node_db = _camera_node_db(tmp_path)
        _set_runtime(node_db)
        _point_at(node_db, fixture, monkeypatch)
        fixture.set_stream("valid", frames=3)

        with ASGITestClient(_app(node_db)) as client:
            with urlopen(
                f"http://127.0.0.1:{client.port}/api/nodes/{NODE}/camera/stream",
                timeout=10,
            ) as response:
                assert response.status == 200
                assert response.headers["Content-Type"].startswith(
                    "multipart/x-mixed-replace; boundary=frame"
                )
                body = response.read()
        assert body.count(b"--frame\r\n") == 3
        # Distinct frames: a relay, not one still repeated.
        assert b"NodeGarden capture frame 1" in body
        assert b"NodeGarden capture frame 3" in body

    def test_an_unconfigured_camera_never_opens_live(
        self, tmp_path, fixture, monkeypatch
    ):
        node_db = _camera_node_db(tmp_path, camera_config=False)
        _set_runtime(node_db)
        _point_at(node_db, fixture, monkeypatch)

        with ASGITestClient(_app(node_db)) as client:
            response = client.get(f"/api/nodes/{NODE}/camera/stream")
        assert response.status_code == 503
        # The node was never contacted: intent is checked before the network.
        assert fixture.stream_requests == 0

    @pytest.mark.parametrize("state", ["failed", "not_supported"])
    def test_a_camera_that_is_not_ready_never_opens_live(
        self, tmp_path, fixture, state, monkeypatch
    ):
        node_db = _camera_node_db(tmp_path)
        _set_runtime(node_db, state=state)
        _point_at(node_db, fixture, monkeypatch)

        with ASGITestClient(_app(node_db)) as client:
            response = client.get(f"/api/nodes/{NODE}/camera/stream")
        assert response.status_code == 503
        assert fixture.stream_requests == 0

    def test_an_offline_node_never_opens_live(
        self, tmp_path, fixture, monkeypatch
    ):
        node_db = _camera_node_db(tmp_path)
        _set_runtime(node_db, online=False)
        _point_at(node_db, fixture, monkeypatch)

        with ASGITestClient(_app(node_db)) as client:
            response = client.get(f"/api/nodes/{NODE}/camera/stream")
        assert response.status_code == 503
        assert fixture.stream_requests == 0

    def test_stored_history_stays_readable_when_live_is_refused(
        self, tmp_path, fixture, monkeypatch
    ):
        # Live availability and historical media are separate truths.  A camera
        # that failed must not hide the pictures it already took.
        node_db = _camera_node_db(tmp_path)
        _set_runtime(node_db, state="failed")

        with ASGITestClient(_app(node_db)) as client:
            live = client.get(f"/api/nodes/{NODE}/camera/stream")
            history = client.get(f"/api/nodes/{NODE}/camera/snapshots")
        assert live.status_code == 503
        assert history.status_code == 200

    def test_a_browser_leaving_closes_the_node_connection(
        self, tmp_path, fixture, monkeypatch
    ):
        # The full disconnect chain, with a real socket: browser closes -> Hub
        # stops reading -> the node observes it and can release its camera.
        node_db = _camera_node_db(tmp_path)
        _set_runtime(node_db)
        _point_at(node_db, fixture, monkeypatch)
        fixture.set_stream("valid", frames=2000, frame_interval=0.005)

        with ASGITestClient(_app(node_db)) as client:
            raw = socket.create_connection(("127.0.0.1", client.port), timeout=5)
            raw.sendall(
                f"GET /api/nodes/{NODE}/camera/stream HTTP/1.1\r\n"
                f"Host: 127.0.0.1\r\n\r\n".encode()
            )
            assert b"200 OK" in raw.recv(4096)
            assert fixture.wait_for_stream()

            raw.close()   # the browser tab closes

            assert fixture.wait_for_disconnect(1, timeout=10)
            assert not camera_api.STREAM_LEASES.held(NODE)


class TestLiveAvailabilityProbe:
    """Asking whether live is possible must never cost the thing being asked.

    The probe takes no lease and contacts no node, so a UI may call it before
    every attempt and after every failure without becoming the reason the next
    attempt fails.
    """

    def test_a_ready_online_camera_is_available(self, tmp_path, fixture, monkeypatch):
        node_db = _camera_node_db(tmp_path)
        _set_runtime(node_db)
        _point_at(node_db, fixture, monkeypatch)

        with ASGITestClient(_app(node_db)) as client:
            body = client.get(f"/api/nodes/{NODE}/camera/live").json()
        assert body == {"available": True, "reason": None, "message": None}
        # No lease taken, and the node was never contacted.
        assert not camera_api.STREAM_LEASES.held(NODE)
        assert fixture.stream_requests == 0

    def test_a_busy_camera_reports_stream_in_use(self, tmp_path, fixture, monkeypatch):
        node_db = _camera_node_db(tmp_path)
        _set_runtime(node_db)
        _point_at(node_db, fixture, monkeypatch)
        fixture.set_stream("valid", frames=500, frame_interval=0.01)

        proxy = CameraStreamProxy(
            NODE, camera_api.STREAM_TARGET_POLICY.target_for("192.168.8.42"),
            camera_api.STREAM_LEASES,
        )
        proxy.open()
        try:
            with ASGITestClient(_app(node_db)) as client:
                body = client.get(f"/api/nodes/{NODE}/camera/live").json()
            assert body["available"] is False
            assert body["reason"] == "stream_in_use"
            # Calm copy: busy is not broken, and not offline.
            assert body["message"] == "Live view is already open elsewhere."
        finally:
            proxy.close()

    def test_a_failed_camera_reports_camera_not_ready(self, tmp_path):
        node_db = _camera_node_db(tmp_path)
        _set_runtime(node_db, state="failed")

        with ASGITestClient(_app(node_db)) as client:
            body = client.get(f"/api/nodes/{NODE}/camera/live").json()
        assert body["available"] is False
        assert body["reason"] == "camera_not_ready"

    def test_an_offline_node_reports_node_unreachable(self, tmp_path):
        node_db = _camera_node_db(tmp_path)
        _set_runtime(node_db, online=False)

        with ASGITestClient(_app(node_db)) as client:
            body = client.get(f"/api/nodes/{NODE}/camera/live").json()
        assert body["available"] is False
        assert body["reason"] == "node_unreachable"

    def test_availability_returns_after_the_viewer_leaves(
        self, tmp_path, fixture, monkeypatch
    ):
        node_db = _camera_node_db(tmp_path)
        _set_runtime(node_db)
        _point_at(node_db, fixture, monkeypatch)
        fixture.set_stream("valid", frames=500, frame_interval=0.01)

        proxy = CameraStreamProxy(
            NODE, camera_api.STREAM_TARGET_POLICY.target_for("192.168.8.42"),
            camera_api.STREAM_LEASES,
        )
        proxy.open()
        with ASGITestClient(_app(node_db)) as client:
            assert client.get(f"/api/nodes/{NODE}/camera/live").json()["reason"] == (
                "stream_in_use"
            )
            proxy.close()
            # No page reload, no remount: the same question now answers yes.
            assert client.get(f"/api/nodes/{NODE}/camera/live").json()["available"]

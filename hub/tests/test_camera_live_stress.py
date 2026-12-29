"""Resource-safety stress for the live Camera view.

Pass 4 hardened the Camera's shared resources; the failures that matter are
not wrong pixels but leaked ones — a lease nobody releases, an upstream socket
nobody closes, a runtime fact quietly rewritten by a failed stream. Those only
appear under repetition, so everything here repeats.

Every cycle runs the real ``CameraStreamProxy`` against the real
``CameraFixture`` over a real socket. The fixture's own counters are the
evidence: the Hub's opinion of how many sockets it closed is not admissible,
the server's count of how many it saw close is.

Nothing here claims anything about a physical camera.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "nodesim"))

from nodesim.camera_fixture import CameraFixture  # noqa: E402

from nodegarden.camera.stream import (  # noqa: E402
    CameraStreamError,
    CameraStreamProxy,
    StreamLeaseRegistry,
    UpstreamTarget,
)

from test_camera_live_stream import (  # noqa: E402
    NODE,
    drain,
    target_for,
)


LIVE_CYCLES = 50


def settled(fixture, timeout: float = 10.0) -> int:
    """Wait for the fixture's own handler threads to return, then report.

    A stalled upstream is stalled on purpose: its handler is parked in a sleep
    and only notices the Hub left when it next writes. That is the fixture
    being slow, not the Hub holding a socket — the Hub's release is asserted
    separately and immediately via the lease. What must be bounded is that no
    upstream stays open *forever*, so this waits rather than sampling.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if fixture.stream_open == 0:
            return 0
        time.sleep(0.05)
    return fixture.stream_open



@pytest.fixture
def fixture():
    with CameraFixture() as camera:
        yield camera


@pytest.fixture
def leases():
    return StreamLeaseRegistry()


# ---------------------------------------------------------------------------
# Repeated open / stop cycles
# ---------------------------------------------------------------------------

def test_fifty_live_cycles_release_every_lease_and_close_every_upstream(
    fixture, leases
):
    """50 open/stop cycles must leave exactly nothing behind.

    A lease that survives one cycle makes the node unwatchable until the Hub
    restarts, and it would not show up in a single-shot test. The loop asserts
    on every iteration rather than only at the end, so a leak names the cycle
    it started in.
    """
    fixture.set_stream("valid", frames=200, frame_interval=0.005)

    opened = 0
    for cycle in range(LIVE_CYCLES):
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        proxy.open()
        opened += 1
        assert fixture.wait_for_stream(timeout=5), f"cycle {cycle}: upstream never opened"
        assert leases.held(NODE), f"cycle {cycle}: an open stream holds its lease"

        # Read real bytes before stopping: a cycle that never relayed anything
        # would prove only that connect/close works.
        first = next(proxy.chunks())
        assert first, f"cycle {cycle}: no bytes relayed"

        proxy.close()
        assert not leases.held(NODE), f"cycle {cycle}: lease survived the stop"

        # The next cycle may open only because the previous one truly ended.
        assert fixture.wait_for_disconnect(count=opened, timeout=5), (
            f"cycle {cycle}: the node never observed the disconnect"
        )

    assert opened == LIVE_CYCLES
    assert fixture.stream_requests == LIVE_CYCLES
    assert fixture.stream_disconnects == LIVE_CYCLES
    assert settled(fixture) == 0, "a zombie upstream is still open"
    assert not leases.held(NODE)


def test_a_lease_freed_by_a_stop_is_immediately_reusable(fixture, leases):
    """Stop then start, with no delay: the classic release-ordering bug."""
    fixture.set_stream("valid", frames=100, frame_interval=0.005)
    for _ in range(10):
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        proxy.open()
        next(proxy.chunks())
        proxy.close()
        # No sleep, no retry loop: the lease must already be free here.
        assert not leases.held(NODE)


# ---------------------------------------------------------------------------
# Failure / recovery alternation
# ---------------------------------------------------------------------------

# Each entry is (fixture mode, kwargs, fails_at_open). A terminal failure of
# any kind must leave the Camera exactly as watchable as a clean stop does.
FAILURE_SEQUENCE = [
    ("valid", {"frames": 4}, False),
    ("abrupt_disconnect", {"frames": 5}, False),
    ("valid", {"frames": 4}, False),
    ("stall", {"frames": 10, "stall_after": 2, "stall_seconds": 10}, False),
    ("valid", {"frames": 4}, False),
    ("bad_boundary", {}, True),
    ("valid", {"frames": 4}, False),
    ("http_500", {}, True),
    ("valid", {"frames": 4}, False),
    ("json", {}, True),
    ("valid", {"frames": 4}, False),
    ("not_jpeg", {"frames": 3}, False),
    ("valid", {"frames": 4}, False),
    # Valid multipart envelope, lying parts: this one opens, then ends.
    ("bad_content_length", {"frames": 2}, False),
    ("valid", {"frames": 4}, False),
]


def test_alternating_failures_never_strand_a_lease_or_an_upstream(fixture, leases):
    """Fail, recover, fail, recover — the lease must survive none of it.

    The interleaved "valid" runs are the assertion that matters: each one
    proves the *previous* failure released everything, because a held lease
    would refuse the next open outright.
    """
    good_runs = 0
    for index, (mode, kwargs, fails_at_open) in enumerate(FAILURE_SEQUENCE):
        fixture.set_stream(mode, **kwargs)
        proxy = CameraStreamProxy(
            NODE, target_for(fixture), leases, stall_timeout=0.5
        )
        label = f"step {index} ({mode})"

        if fails_at_open:
            with pytest.raises(CameraStreamError):
                proxy.open()
            assert proxy.bytes_relayed == 0, f"{label}: bytes escaped a refused upstream"
        else:
            proxy.open()
            drain(proxy)
            proxy.close()

        assert not leases.held(NODE), f"{label}: lease stranded"

        if mode == "valid":
            good_runs += 1

    assert good_runs == FAILURE_SEQUENCE.count(("valid", {"frames": 4}, False))
    assert settled(fixture) == 0, "a failure left an upstream open"
    assert not leases.held(NODE)


def test_repeated_identical_failures_do_not_accumulate(fixture, leases):
    """The same failure 25 times must cost the same as failing once."""
    fixture.set_stream("http_500")
    for _ in range(25):
        proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
        with pytest.raises(CameraStreamError):
            proxy.open()
        assert not leases.held(NODE)

    # And the Camera is still watchable afterwards.
    fixture.set_stream("valid", frames=3)
    proxy = CameraStreamProxy(NODE, target_for(fixture), leases)
    proxy.open()
    body = drain(proxy)
    assert b"--frame" in body
    assert not leases.held(NODE)
    assert settled(fixture) == 0


def test_an_unreachable_node_repeated_does_not_leak_leases(leases):
    """No fixture at all: connect failure is the most common real failure."""
    for _ in range(25):
        proxy = CameraStreamProxy(
            NODE, UpstreamTarget(ip="127.0.0.1", port=1), leases,
            connect_timeout=1.0,
        )
        with pytest.raises(CameraStreamError):
            proxy.open()
        assert not leases.held(NODE)


# ---------------------------------------------------------------------------
# Slow upstream
# ---------------------------------------------------------------------------

def test_a_slow_upstream_still_relays_and_still_cleans_up(fixture, leases):
    """A slow camera is a working camera, not a stalled one.

    The distinction is load-bearing: the stall timeout must not fire on an
    upstream that is merely unhurried, or a real ESP32-CAM under load would be
    disconnected mid-view.
    """
    fixture.set_stream("slow", frames=4)
    proxy = CameraStreamProxy(NODE, target_for(fixture), leases, stall_timeout=2.0)
    started = time.monotonic()
    proxy.open()
    body = drain(proxy)
    elapsed = time.monotonic() - started

    # 4 frames at the fixture's 0.05s slow cadence: really paced, not instant.
    assert elapsed >= 0.15, "the fixture did not actually pace the frames"
    assert body.count(b"--frame\r\n") == 4, "a slow stream lost frames"
    assert not leases.held(NODE)
    assert settled(fixture) == 0

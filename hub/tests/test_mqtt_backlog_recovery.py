"""MQTT backlog recovery — the hub's persistent session must survive its own restart.

Nodes buffer measurements locally while they cannot reach the broker, then flush
them as QoS1 publishes the moment MQTT is back. On a full-stack restart the node
reconnects and flushes *before* the hub has finished booting, so the broker has
to hold those messages for the hub's offline persistent session and replay them.

That failed in production: `per_listener_settings true` stops Mosquitto 2.0.20
queueing for a disconnected session, so an 18-measurement backlog was dropped
silently. The config assertions below lock the root cause; the integration tests
prove the queue contract against a real broker rather than a mocked one.
"""

import shutil
import subprocess
import textwrap
import uuid
from pathlib import Path

import pytest

from nodegarden.ingestion.influx_writer import build_sensor_data


REPO = Path(__file__).resolve().parents[2]
MOSQUITTO_CONF = REPO / "config" / "mosquitto" / "mosquitto.conf"
MOSQUITTO_IMAGE = "eclipse-mosquitto:2.0.20"


def conf_text() -> str:
    return MOSQUITTO_CONF.read_text()


def directives(text: str) -> dict[str, str]:
    """Parse `key value` config lines, ignoring comments and blanks."""
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition(" ")
        out[key] = value.strip()
    return out


# ── Config contract (no broker required) ──────────────────────────


def test_per_listener_settings_is_not_enabled():
    """The regression guard: this directive breaks offline queueing.

    Mosquitto cannot evaluate a per-listener security context for a session
    that is not connected, so QoS1 messages for the offline hub are dropped
    instead of queued.
    """
    assert "per_listener_settings" not in directives(conf_text())


def test_broker_requires_authentication_globally():
    conf = directives(conf_text())
    assert conf["allow_anonymous"] == "false"
    assert conf["password_file"] == "/mosquitto/config/password_file"


def test_persistence_is_enabled():
    conf = directives(conf_text())
    assert conf["persistence"] == "true"
    assert conf["persistence_location"] == "/mosquitto/data/"


def test_autosave_interval_bounds_the_abrupt_failure_window():
    """A clean shutdown always writes; this bounds everything else.

    Sessions, subscriptions and the queued backlog only reach disk on
    shutdown or on this timer, so the value is the documented loss window
    for an abrupt failure (power loss, SIGKILL) — 60s, well below
    Mosquitto's 1800s default. It must stay a periodic save: 0 would mean
    "only on shutdown", which drops the bound entirely.
    """
    conf = directives(conf_text())
    assert conf["autosave_interval"] == "60"


def test_queue_limits_are_explicit_and_bounded():
    """Mosquitto's 1000-message default must not silently define the contract.

    A node buffers at most NG_PUBLISH_BUFFER_MAX (150) measurements, so the
    bound has to clear a multi-node simultaneous flush by a wide margin — but
    must stay bounded, because queued messages live in broker memory.
    """
    conf = directives(conf_text())
    max_messages = int(conf["max_queued_messages"])
    max_bytes = int(conf["max_queued_bytes"])

    assert max_messages >= 150 * 32, "must clear 32 nodes flushing full buffers"
    assert max_messages != 0, "0 means unlimited — the bound must be real"
    assert max_bytes != 0, "0 means unlimited — the bound must be real"
    # Under ~450-byte measurement payloads the message count should bind first,
    # so overflow behaviour is predictable rather than payload-size dependent.
    assert max_bytes > max_messages * 450


# ── Real-broker integration ───────────────────────────────────────


def docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    probe = subprocess.run(
        ["docker", "image", "inspect", MOSQUITTO_IMAGE],
        capture_output=True,
    )
    return probe.returncode == 0


requires_broker = pytest.mark.skipif(
    not docker_available(),
    reason=f"needs docker and a local {MOSQUITTO_IMAGE} image",
)


class Broker:
    """A throwaway Mosquitto running the repository's own configuration."""

    USER = "nodegarden_hub"
    PASSWORD = "backlog-test-pw"

    def __init__(self, tmp_path: Path, overrides: str = ""):
        self.name = f"ng-backlog-test-{uuid.uuid4().hex[:8]}"
        self.conf_dir = tmp_path / "conf"
        self.conf_dir.mkdir(parents=True, exist_ok=True)
        (self.conf_dir / "mosquitto.conf").write_text(conf_text() + overrides)

    def _run(self, *args, **kwargs):
        return subprocess.run(args, capture_output=True, text=True, **kwargs)

    def start(self):
        self._run(
            "docker", "run", "--rm", "-v", f"{self.conf_dir}:/c",
            MOSQUITTO_IMAGE, "mosquitto_passwd", "-b", "-c",
            "/c/password_file", self.USER, self.PASSWORD,
        )
        started = self._run(
            "docker", "run", "-d", "--name", self.name,
            "-v", f"{self.conf_dir}:/mosquitto/config",
            MOSQUITTO_IMAGE,
        )
        assert started.returncode == 0, started.stderr
        self._wait_ready()

    def _wait_ready(self):
        for _ in range(40):
            # An anonymous CONNECT must be refused (rc 5) once the broker is up.
            probe = self.exec("mosquitto_sub -h 127.0.0.1 -t x -E; echo rc=$?")
            if "rc=5" in probe.stdout:
                return
            subprocess.run(["sleep", "0.25"])
        raise RuntimeError("broker did not become ready")

    def exec(self, script: str):
        return self._run("docker", "exec", self.name, "sh", "-c", script)

    def restart(self):
        assert self._run("docker", "restart", self.name).returncode == 0
        self._wait_ready()

    def stop(self):
        self._run("docker", "rm", "-f", self.name)

    # Convenience wrappers -------------------------------------------------

    def auth(self) -> str:
        return f"-u {self.USER} -P {self.PASSWORD}"

    def establish_session(self, client_id: str, topic: str):
        """Connect with clean_session=false, subscribe, disconnect cleanly."""
        self.exec(
            f"mosquitto_sub -h 127.0.0.1 {self.auth()} "
            f"-i {client_id} -c -q 1 -t '{topic}' -W 2"
        )

    def publish(self, topic: str, payload: str):
        result = self.exec(
            f"mosquitto_pub -h 127.0.0.1 {self.auth()} -q 1 "
            f"-t '{topic}' -m '{payload}'"
        )
        assert result.returncode == 0, result.stderr

    def drain(self, client_id: str, topic: str, seconds: int = 4) -> list[str]:
        result = self.exec(
            f"mosquitto_sub -h 127.0.0.1 {self.auth()} "
            f"-i {client_id} -c -q 1 -t '{topic}' -W {seconds}"
        )
        return [line for line in result.stdout.splitlines() if line.strip()]


@pytest.fixture
def broker(tmp_path):
    b = Broker(tmp_path)
    b.start()
    yield b
    b.stop()


@requires_broker
def test_qos1_message_is_queued_while_subscriber_is_offline(broker):
    broker.establish_session("nodegarden-hub", "nodegarden/+/+")
    broker.publish("nodegarden/90723c/air_temp_1", "queued-while-offline")

    delivered = broker.drain("nodegarden-hub", "nodegarden/+/+")

    assert "queued-while-offline" in delivered


@requires_broker
def test_whole_backlog_is_replayed_not_just_the_latest(broker):
    """A node flushes its whole buffer at once — every message must survive.

    This is what retained messages could not do: retain keeps one payload per
    topic, the session queue keeps every matching QoS1 message.
    """
    broker.establish_session("nodegarden-hub", "nodegarden/+/+")
    for i in range(18):  # the size of the backlog lost in production
        broker.publish("nodegarden/90723c/air_temp_1", f"sample-{i:02d}")

    delivered = broker.drain("nodegarden-hub", "nodegarden/+/+", seconds=6)

    assert delivered == [f"sample-{i:02d}" for i in range(18)]


@requires_broker
def test_session_and_backlog_survive_a_broker_restart(broker):
    """The full-stack case: broker and hub both restart, node flushes first."""
    broker.establish_session("nodegarden-hub", "nodegarden/+/+")
    broker.restart()

    # Node reconnects and flushes before the hub is back.
    broker.publish("nodegarden/90723c/air_temp_1", "flushed-after-restart")
    delivered = broker.drain("nodegarden-hub", "nodegarden/+/+")

    assert "flushed-after-restart" in delivered


@requires_broker
def test_queue_overflow_is_bounded_and_keeps_the_oldest(tmp_path):
    """The guarantee is bounded: past the cap, newly arriving messages drop."""
    b = Broker(tmp_path, overrides="\nmax_queued_messages 5\n")
    b.start()
    try:
        b.establish_session("nodegarden-hub", "nodegarden/+/+")
        for i in range(10):
            b.publish("nodegarden/90723c/air_temp_1", f"sample-{i:02d}")

        delivered = b.drain("nodegarden-hub", "nodegarden/+/+")

        assert delivered == [f"sample-{i:02d}" for i in range(5)]
    finally:
        b.stop()


# ── QoS1 redelivery safety ────────────────────────────────────────


def test_replayed_measurement_writes_the_same_influx_point():
    """QoS1 is at-least-once, so a replayed measurement may arrive twice.

    An InfluxDB point is identified by measurement + tag set + timestamp, so an
    identical payload overwrites its own point instead of creating a duplicate
    sample. Byte-identical line protocol is what makes the replay safe.
    """
    payload = {
        "value": 25.85,
        "unit": "°C",
        "ts": 1786464446,
        "power_policy": "wired",
        "runtime_mode": "continuous",
    }

    ts_ns = 1786464446 * 10**9
    first = build_sensor_data("90723c", "air_temp_1", payload, ts_ns)
    second = build_sensor_data("90723c", "air_temp_1", payload, ts_ns)

    assert first == second
    # The node's own source timestamp, not hub receive time — a replayed
    # sample lands back in its original slot rather than at reconnect.
    assert first.endswith(str(ts_ns))
    assert "node_id=90723c" in first
    assert "measurement_id=air_temp_1" in first

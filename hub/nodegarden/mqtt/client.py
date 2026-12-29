"""
MQTT client wrapper.

Uses paho-mqtt with:
- Stable client ID: "nodegarden-hub"
- Persistent session: clean_session=false
- Auto-reconnect: exponential backoff 1s → 30s
- Credentials loaded from SQLite hub_secrets

All per HUB_FAILURE_HANDLING.md Category 2 requirements.
"""

import logging
import sqlite3
import threading
from typing import Callable

log = logging.getLogger(__name__)

# paho-mqtt is an external dependency — import is deferred to
# allow the module to load even when paho is not installed (tests).
try:
    import paho.mqtt.client as mqtt

    PAHO_AVAILABLE = True
except ImportError:
    mqtt = None  # type: ignore
    PAHO_AVAILABLE = False


class MQTTClient:
    """Hub MQTT client with auto-reconnect and credential loading.

    The client runs its network loop in a background thread
    (loop_start). Callbacks fire on that thread. Message
    handlers should be non-blocking — offload heavy work to
    a queue or executor.
    """

    def __init__(
        self,
        broker_host: str,
        broker_port: int,
        client_id: str = "nodegarden-hub",
        reconnect_min_delay: int = 1,
        reconnect_max_delay: int = 30,
    ):
        if not PAHO_AVAILABLE:
            raise RuntimeError(
                "paho-mqtt is not installed. "
                "Install with: pip install paho-mqtt"
            )

        self._broker_host = broker_host
        self._broker_port = broker_port
        self._connected = threading.Event()
        self._message_handlers: list[Callable] = []

        # Create client with persistent session
        self._client = mqtt.Client(
            client_id=client_id,
            clean_session=False,
            protocol=mqtt.MQTTv311,
        )

        # Auto-reconnect with exponential backoff
        self._client.reconnect_delay_set(
            min_delay=reconnect_min_delay,
            max_delay=reconnect_max_delay,
        )

        # Register internal callbacks
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message

    def load_credentials(self, db_path: str) -> None:
        """Load hub_internal MQTT credentials from SQLite.

        Called before connect(). Reads the plaintext password
        from hub_secrets — FastAPI reads from SQLite, not from
        the Mosquitto password_file (per DOCKER_COMPOSE.md).
        """
        conn = sqlite3.connect(db_path)
        try:
            row = conn.execute(
                "SELECT username FROM broker_credentials "
                "WHERE role = 'hub_internal' AND status = 'active'"
            ).fetchone()
            if not row:
                raise RuntimeError(
                    "No active hub_internal credential in broker_credentials"
                )
            username = row[0]

            row = conn.execute(
                "SELECT secret_blob FROM hub_secrets "
                "WHERE secret_key = 'mqtt:hub_internal:password' "
                "AND status = 'active'"
            ).fetchone()
            if not row:
                raise RuntimeError(
                    "No active hub_internal password in hub_secrets"
                )
            password = row[0]
        finally:
            conn.close()

        self._client.username_pw_set(username, password)
        log.info("MQTT credentials loaded (username: %s)", username)

    def add_message_handler(self, handler: Callable) -> None:
        """Register a message handler.

        Handlers are called on the MQTT network thread with
        (client, userdata, message) arguments. Keep handlers
        non-blocking.
        """
        self._message_handlers.append(handler)

    def connect(self) -> None:
        """Connect to the broker and start the network loop.

        The background thread handles reconnection automatically.
        """
        log.info(
            "Connecting to MQTT broker at %s:%d",
            self._broker_host, self._broker_port,
        )
        self._client.connect_async(
            self._broker_host, self._broker_port, keepalive=60
        )
        self._client.loop_start()

    def subscribe(self, topic: str, qos: int = 1) -> None:
        """Subscribe to a topic. Safe to call before connected.

        For persistent sessions, Mosquitto remembers subscriptions
        across reconnects — but we re-subscribe in on_connect to
        handle first-time connections and session expiry.
        """
        self._client.subscribe(topic, qos)
        log.info("Subscribed to %s (QoS %d)", topic, qos)

    def publish(
        self, topic: str, payload: str, qos: int = 1, retain: bool = False
    ) -> None:
        """Queue a publish or raise when the transport rejects the attempt."""
        info = self._client.publish(topic, payload, qos=qos, retain=retain)
        rc = getattr(info, "rc", 0)
        if rc != 0:
            raise RuntimeError(f"MQTT publish rejected with rc={rc}")

    @property
    def is_connected(self) -> bool:
        return self._connected.is_set()

    def disconnect(self) -> None:
        """Graceful disconnect. Stops the network loop thread."""
        self._client.loop_stop()
        self._client.disconnect()
        self._connected.clear()
        log.info("MQTT client disconnected")

    # ── Internal callbacks ─────────────────────────────────────

    def _on_connect(self, client, userdata, flags, rc):
        if rc == 0:
            self._connected.set()
            session_present = flags.get("session present", 0)
            log.info(
                "MQTT connected (session_present=%s)",
                bool(session_present),
            )
            # Re-subscribe on every connect — handles first
            # connect and session expiry.
            self._resubscribe()
        else:
            log.error("MQTT connection failed (rc=%d)", rc)

    def _on_disconnect(self, client, userdata, rc):
        self._connected.clear()
        if rc == 0:
            log.info("MQTT disconnected (clean)")
        else:
            log.warning(
                "MQTT disconnected unexpectedly (rc=%d), "
                "auto-reconnect active",
                rc,
            )

    def _on_message(self, client, userdata, message):
        for handler in self._message_handlers:
            try:
                handler(client, userdata, message)
            except Exception:
                log.exception(
                    "Error in MQTT message handler for topic %s",
                    message.topic,
                )

    def _resubscribe(self) -> None:
        """Re-subscribe to all topics after (re)connect.

        Four patterns cover all node communication:
        1. nodegarden/+/+ → all provisioned 3-segment topics
           (measurements, status acks, camera notifications)
        2. nodegarden/unprovisioned/+/hardware_info → discovery
        3. nodegarden/unprovisioned/+/status → onboarding acks
        4. nodegarden/session/+/hello → OTA session hellos (F1-B §4.1;
           four levels, so pattern 1 never matches them)
        """
        topics = [
            ("nodegarden/+/+", 1),
            ("nodegarden/unprovisioned/+/hardware_info", 1),
            ("nodegarden/unprovisioned/+/status", 1),
            ("nodegarden/session/+/hello", 1),
        ]
        for topic, qos in topics:
            self._client.subscribe(topic, qos)
        log.info("Subscribed to %d topic pattern(s)", len(topics))

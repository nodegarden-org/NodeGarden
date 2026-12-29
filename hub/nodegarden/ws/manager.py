"""
WebSocket connection manager.

Tracks all active WebSocket connections and their channel
subscriptions. Broadcasts events to matching connections.

Thread safety: broadcast_sync() is safe to call from the MQTT
thread. It schedules the async broadcast on the event loop.
"""

import asyncio
import json
import logging
import secrets
from datetime import datetime, timezone

from starlette.websockets import WebSocket, WebSocketState

from .channels import validate_channel

log = logging.getLogger(__name__)


class Connection:
    """A single WebSocket connection with its subscriptions."""

    __slots__ = ("ws", "session_id", "channels")

    def __init__(self, ws: WebSocket, session_id: str):
        self.ws = ws
        self.session_id = session_id
        self.channels: set[str] = set()


class ConnectionManager:
    """Manages all WebSocket connections.

    Single instance stored on app.state. Used by:
    - The WebSocket endpoint handler (subscribe/unsubscribe)
    - The ingestion pipeline (sensor_reading, diagnostics_update)
    - REST handlers (node_updated, alert_triggered)
    """

    def __init__(self):
        self._connections: dict[str, Connection] = {}
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        """Store the main event loop for cross-thread broadcasting."""
        self._loop = loop

    @property
    def connection_count(self) -> int:
        return len(self._connections)

    # ── Connection lifecycle ───────────────────────────────────

    async def connect(self, ws: WebSocket) -> Connection:
        """Accept a new WebSocket connection."""
        await ws.accept()
        session_id = f"ws_{secrets.token_hex(8)}"
        conn = Connection(ws, session_id)
        self._connections[session_id] = conn

        await self._send_control(conn, {
            "type": "connected",
            "session_id": session_id,
        })

        log.info(
            "WebSocket connected: %s (total: %d)",
            session_id, len(self._connections),
        )
        return conn

    def disconnect(self, conn: Connection) -> None:
        """Remove a connection after close."""
        self._connections.pop(conn.session_id, None)
        log.info(
            "WebSocket disconnected: %s (total: %d)",
            conn.session_id, len(self._connections),
        )

    # ── Subscription management ────────────────────────────────

    async def subscribe(
        self, conn: Connection, channels: list[str]
    ) -> list[str]:
        """Add channels to a connection's subscriptions.

        Returns the list of accepted channels (invalid ones
        silently dropped). Already-subscribed channels are no-ops
        but still appear in the accepted list.
        """
        accepted = []
        for ch in channels:
            if validate_channel(ch):
                conn.channels.add(ch)
                accepted.append(ch)

        await self._send_control(conn, {
            "type": "subscribed",
            "channels": accepted,
        })
        return accepted

    async def unsubscribe(
        self, conn: Connection, channels: list[str]
    ) -> list[str]:
        """Remove channels from a connection's subscriptions.

        Returns the list of actually removed channels.
        """
        removed = []
        for ch in channels:
            if ch in conn.channels:
                conn.channels.discard(ch)
                removed.append(ch)

        await self._send_control(conn, {
            "type": "unsubscribed",
            "channels": removed,
        })
        return removed

    # ── Broadcasting ───────────────────────────────────────────

    async def broadcast(
        self, channel: str, event: str, payload: dict
    ) -> None:
        """Send an event to all connections subscribed to channel.

        Failed sends are caught per-connection — one broken socket
        doesn't block delivery to others.
        """
        message = json.dumps({
            "channel": channel,
            "event": event,
            "payload": payload,
            "timestamp": datetime.now(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
        })

        dead: list[str] = []
        for session_id, conn in self._connections.items():
            if channel not in conn.channels:
                continue
            try:
                if conn.ws.client_state == WebSocketState.CONNECTED:
                    await conn.ws.send_text(message)
            except Exception:
                dead.append(session_id)

        # Clean up dead connections
        for sid in dead:
            self._connections.pop(sid, None)

    def broadcast_sync(
        self, channel: str, event: str, payload: dict
    ) -> None:
        """Thread-safe broadcast from non-async code (MQTT thread).

        Schedules the async broadcast on the main event loop.
        Fire-and-forget — does not wait for delivery.
        """
        if self._loop is None or self._loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self.broadcast(channel, event, payload),
                self._loop,
            )
        except RuntimeError:
            pass  # Loop closed during shutdown

    # ── Internal ───────────────────────────────────────────────

    async def _send_control(self, conn: Connection, msg: dict) -> None:
        """Send a control message to a single connection."""
        try:
            if conn.ws.client_state == WebSocketState.CONNECTED:
                await conn.ws.send_text(json.dumps(msg))
        except Exception:
            pass

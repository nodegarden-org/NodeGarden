"""
WebSocket endpoint — /ws

Single multiplexed WebSocket. Client sends subscribe/unsubscribe
messages, hub pushes events on subscribed channels.

Malformed messages are silently ignored per spec.
"""

import json
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .manager import ConnectionManager

log = logging.getLogger(__name__)

router = APIRouter()


def _get_manager(ws: WebSocket) -> ConnectionManager:
    return ws.app.state.ws_manager


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    """Main WebSocket handler.

    Lifecycle:
    1. Accept connection, send "connected" control message
    2. Receive loop: process subscribe/unsubscribe messages
    3. On disconnect: clean up subscriptions
    """
    manager = _get_manager(ws)
    conn = await manager.connect(ws)

    try:
        while True:
            raw = await ws.receive_text()
            await _handle_client_message(manager, conn, raw)
    except WebSocketDisconnect:
        pass
    except Exception:
        log.debug(
            "WebSocket error for %s", conn.session_id, exc_info=True
        )
    finally:
        manager.disconnect(conn)


async def _handle_client_message(
    manager: ConnectionManager,
    conn,
    raw: str,
) -> None:
    """Process a single client message.

    Malformed messages are silently ignored — no connection
    termination for bad input, only for abuse.
    """
    try:
        msg = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return

    if not isinstance(msg, dict):
        return

    action = msg.get("action")
    channels = msg.get("channels")

    if not isinstance(channels, list):
        return

    # Filter to strings only
    channels = [c for c in channels if isinstance(c, str)]

    if action == "subscribe":
        await manager.subscribe(conn, channels)
    elif action == "unsubscribe":
        await manager.unsubscribe(conn, channels)
    # Unknown actions silently ignored

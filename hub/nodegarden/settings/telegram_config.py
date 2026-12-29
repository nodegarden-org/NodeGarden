"""Read the same active Telegram configuration for status, tests and delivery."""

import json
import threading
from weakref import WeakValueDictionary


# One hub process. Only automatic handoff and changes to the same channel
# share this lock. The registry lock never covers SQLite or transport I/O.
_registry_lock = threading.Lock()
_channel_locks = WeakValueDictionary()


def channel_lock(channel_id: str):
    with _registry_lock:
        lock = _channel_locks.get(channel_id)
        if lock is None:
            lock = _channel_locks[channel_id] = threading.RLock()
        return lock


def active_telegram_config(status: object, secret_blob: object) -> dict[str, str] | None:
    """Keep the legacy presence check shared. No I/O or external verification."""
    if status != "active" or not isinstance(secret_blob, str):
        return None
    try:
        config = json.loads(secret_blob)
    except (ValueError, RecursionError):
        return None
    if not isinstance(config, dict):
        return None
    token, chat = config.get("bot_token"), config.get("chat_id")
    if not isinstance(token, str) or not isinstance(chat, str):
        return None
    if not token.strip() or not chat.strip():
        return None
    return {"bot_token": token, "chat_id": chat}

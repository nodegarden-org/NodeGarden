"""
Notification dispatcher.

Alert events are created on the MQTT ingestion thread. Sending a
Telegram message is a blocking HTTP call (~100-500ms, up to 10s on
failure), so it must NOT run on that thread. The dispatcher owns a
queue and a daemon worker thread: the evaluator enqueues a lightweight
job (non-blocking), the worker performs the blocking send on its own
thread with its own SQLite connection (thread-local, WAL = safe reads).

Gating (checked on the worker thread):
  - hub_settings.global_notifications_enabled must be true
  - the payload's `notify` flag must be true
  - the channel must be enabled and configured

Delivery is best-effort: a failed send is logged (rate-limited) and
skipped; the alert event itself is already persisted and broadcast over
WebSocket, so a missed Telegram message is not data loss. No retry for
Alpha.
"""

import json
import logging
import queue
import sqlite3
import threading
import time
from datetime import datetime, timezone
from urllib.request import Request, urlopen

from ..settings.telegram_config import active_telegram_config, channel_lock

log = logging.getLogger(__name__)

_SEVERITY_EMOJI = {
    "info": "\u2139\ufe0f",      # ℹ️
    "warning": "\U0001f7e1",     # 🟡
    "error": "\U0001f7e0",       # 🟠
    "critical": "\U0001f534",    # 🔴
}
_RESOLVE_EMOJI = "\u2705"        # ✅

_QUEUE_MAXSIZE = 1000
_LOG_RATE_LIMIT_SECONDS = 300


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def telegram_send(bot_token: str, chat_id, text: str) -> None:
    """Send a Telegram message. Raises on failure."""
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    data = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
    req = Request(url, data=data, headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=10) as resp:
        resp.read()


class NotificationDispatcher:
    """Non-blocking alert notification delivery via a worker thread.

    `sender` is injectable for tests: sender(bot_token, chat_id, text).
    """

    def __init__(self, db, sender=None):
        self._db = db
        self._sender = sender or telegram_send
        self._q: queue.Queue = queue.Queue(maxsize=_QUEUE_MAXSIZE)
        self._worker: threading.Thread | None = None
        self._running = False
        self._log_last: dict[str, float] = {}

    # ── lifecycle ──────────────────────────────────────────────

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._worker = threading.Thread(
            target=self._run, name="notif-dispatch", daemon=True
        )
        self._worker.start()

    def stop(self) -> None:
        self._running = False
        try:
            self._q.put_nowait(None)  # wake the worker so it can exit
        except queue.Full:
            pass

    # ── producer side (MQTT thread) ────────────────────────────

    def _recipients(self):
        # Capture only public IDs and versions, including while another job
        # is blocking the worker. Never put credentials in the queue.
        return [tuple(row) for row in self._db.get_connection().execute("""
            SELECT channel_id, config_version FROM notification_channels
            WHERE enabled = 1 AND channel_type = 'telegram' ORDER BY rowid
        """)]

    def notify(self, kind: str, payload: dict) -> None:
        """One local metadata read. Never wait for a transport or queue space."""
        try:
            recipients = self._recipients() if payload.get("notify", True) else []
            self._q.put_nowait((kind, {**payload, "_recipients": recipients}))
        except sqlite3.Error:
            log.warning("Notification recipients unavailable, skipping delivery")
        except queue.Full:
            log.warning("Notification queue full; dropping %s event", kind)

    # ── consumer side (worker thread) ──────────────────────────

    def _run(self) -> None:
        while self._running:
            item = self._q.get()
            if item is None:
                break
            kind, payload = item
            try:
                self._dispatch(kind, payload)
            except Exception:
                log.exception("Notification dispatch crashed")

    def _rate_limited_log(self, key: str, msg: str, *args) -> None:
        now = time.time()
        if now - self._log_last.get(key, 0) >= _LOG_RATE_LIMIT_SECONDS:
            log.warning(msg, *args)
            self._log_last[key] = now

    def _dispatch(self, kind: str, payload: dict) -> None:
        """Runs on the worker thread. Own SQLite connection."""
        conn = self._db.get_connection()

        # Global gate
        row = conn.execute(
            "SELECT value_json FROM hub_settings "
            "WHERE setting_key = 'global_notifications_enabled'"
        ).fetchone()
        if row is not None and json.loads(row["value_json"]) is False:
            return

        # Per-payload notify gate
        if not payload.get("notify", True):
            return

        channels = payload.get("_recipients")
        if channels is None:  # Direct dispatch without queueing.
            channels = self._recipients()
        if not channels:
            return

        text = self._format(kind, payload, conn)
        now = _now_iso()
        for channel_id, version in channels:
            # Serialize only with edits to this recipient. No transaction
            # spans the transport. Other recipients remain independently editable.
            with channel_lock(channel_id):
                row = conn.execute("""
                    SELECT hs.status, hs.secret_blob
                    FROM notification_channels nc
                    JOIN hub_secrets hs ON nc.secret_id = hs.secret_id
                    WHERE nc.channel_id = ? AND nc.config_version = ? AND nc.enabled = 1
                      AND nc.channel_type = 'telegram'
                      AND NOT EXISTS (
                          SELECT 1 FROM hub_settings
                          WHERE setting_key = 'global_notifications_enabled'
                            AND json_extract(value_json, '$') = 0
                      )
                """, (channel_id, version)).fetchone()
                if row is None:
                    continue
                cfg = active_telegram_config(row["status"], row["secret_blob"])
                if cfg is None:
                    continue
                try:
                    self._sender(cfg["bot_token"], cfg["chat_id"], text)
                    conn.execute("""
                        UPDATE notification_channels
                        SET last_sent_at = ?, last_sent_version = config_version
                        WHERE channel_id = ? AND config_version = ?
                    """, (now, channel_id, version))
                except Exception as exc:
                    # Transport errors may contain the entire request URL.
                    self._rate_limited_log(
                        channel_id, "Notification delivery failed for channel %s (%s)",
                        channel_id, type(exc).__name__,
                    )

    def _format(self, kind: str, p: dict, conn) -> str:
        """Build the message text. Resolves node/garden names here."""
        node_name = p.get("node_id")
        garden_name = None
        node_id = p.get("node_id")
        if node_id:
            r = conn.execute(
                """
                SELECT n.name AS node_name, g.name AS garden_name
                FROM nodes n
                LEFT JOIN gardens g ON n.garden_id = g.garden_id
                WHERE n.node_id = ?
                """,
                (node_id,),
            ).fetchone()
            if r:
                node_name = r["node_name"] or node_id
                garden_name = r["garden_name"]

        measurement = p.get("measurement_id", "")
        when = (p.get("triggered_at") or p.get("resolved_at") or "")
        when = when[:16].replace("T", " ")

        if kind == "resolved":
            title = p.get("title") or measurement
            lines = [f"{_RESOLVE_EMOJI} Resolved: {title}",
                     f"Node: {node_name} \u00b7 {measurement}"]
        else:
            emoji = _SEVERITY_EMOJI.get(p.get("severity", "warning"), "\U0001f514")
            title = p.get("title") or p.get("rule_name") or measurement
            lines = [f"{emoji} {title}",
                     f"Node: {node_name} \u00b7 {measurement}"]
            val = p.get("trigger_value")
            if val is not None:
                lines.append(f"Value: {val}")

        tail = []
        if garden_name:
            tail.append(f"Garden: {garden_name}")
        if when:
            tail.append(f"{when} UTC")
        if tail:
            lines.append(" \u00b7 ".join(tail))
        return "\n".join(lines)

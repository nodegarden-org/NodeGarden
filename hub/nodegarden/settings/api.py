"""Hub Settings API — settings CRUD, notification channels, broker credentials.

IMPORTANT: Notification, broker and media-storage routes are defined BEFORE
/{setting_key} to prevent the path parameter from capturing "notifications",
"broker" and "media-storage".

What a user may change is decided in one place — settings/contract.py. This
module only enforces it. A key that is not user-configurable is refused rather
than stored, so no Settings response ever implies a write took effect that the
runtime will not honour.
"""

import json, logging, os, secrets
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StrictInt
from ..api.deps import get_db
from ..db.sqlite import SQLiteManager
from ..init.credentials import (
    MosquittoPasswdMissingError,
    _check_mosquitto_passwd_available,
    _compute_mosquitto_hash,
    _generate_password,
    secret_key_for_role,
)
from .telegram_config import active_telegram_config, channel_lock
from .contract import (
    INTERNAL_SETTINGS,
    MEDIA_RETENTION_KEYS,
    SETUP_MANAGED_SETTINGS,
    USER_CONFIGURABLE_SETTINGS,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings", tags=["settings"])

def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

# Convenience view of the contract for callers that only need the predicate.
_SETTING_VALIDATORS = {
    key: spec.validate for key, spec in USER_CONFIGURABLE_SETTINGS.items()
}

_SETUP_MANAGED_KEYS = set(SETUP_MANAGED_SETTINGS)

# Telegram credentials are opaque to us — we never verify them against
# Telegram at write time, only that they are structurally usable. Generous
# ceilings that still refuse a pasted essay.
_MAX_BOT_TOKEN_LENGTH = 512
_MAX_CHAT_ID_LENGTH = 128
_TELEGRAM_FIELDS = ("bot_token", "chat_id")


# ── Telegram credential handling ───────────────────────────────

def _clean_telegram_config(config: object) -> dict:
    """Validate a COMPLETE Telegram credential object and return it trimmed.

    Structural only. A well-formed but wrong token is stored and then fails the
    explicit Test action honestly — claiming external validity at write time
    would be a promise this endpoint cannot keep.
    """
    if not isinstance(config, dict):
        raise HTTPException(422, detail="config must be an object")
    if set(config) - set(_TELEGRAM_FIELDS):
        # A typo'd field would otherwise produce a channel that reports
        # Configured and can never deliver.
        raise HTTPException(422, detail="Unsupported Telegram configuration field")
    cleaned = {}
    for field, limit in (
        ("bot_token", _MAX_BOT_TOKEN_LENGTH),
        ("chat_id", _MAX_CHAT_ID_LENGTH),
    ):
        value = config.get(field)
        if value is None:
            raise HTTPException(422, detail=f"telegram requires {field}")
        if not isinstance(value, str):
            raise HTTPException(422, detail=f"{field} must be a string")
        trimmed = value.strip()
        if not trimmed:
            raise HTTPException(422, detail=f"{field} must not be empty")
        if len(trimmed) > limit:
            raise HTTPException(422, detail=f"{field} must be at most {limit} characters")
        cleaned[field] = trimmed
    return cleaned


# ══════════════════════════════════════════════════════════════
# NOTIFICATION + BROKER + MEDIA routes MUST come BEFORE /{setting_key}
# ══════════════════════════════════════════════════════════════

# ── Notification Channels ──────────────────────────────────────

def _global_notifications_enabled(conn) -> bool:
    row = conn.execute(
        "SELECT value_json FROM hub_settings WHERE setting_key='global_notifications_enabled'"
    ).fetchone()
    return json.loads(row["value_json"]) if row else True


def _project_channel(conn, row) -> dict:
    """Public projection of one channel. Never includes credential material."""
    configured = False
    if row["channel_type"] == "telegram" and row["secret_id"]:
        sec = conn.execute(
            "SELECT status, secret_blob FROM hub_secrets WHERE secret_id=?",
            (row["secret_id"],),
        ).fetchone()
        configured = (
            sec is not None
            and active_telegram_config(sec["status"], sec["secret_blob"]) is not None
        )
    return {
        "channel_id": row["channel_id"],
        "channel_type": row["channel_type"],
        "label": row["label"],
        "configured": configured,
        "enabled": bool(row["enabled"]),
        "config_version": row["config_version"],
        "last_test_id": row["last_test_id"],
        "last_sent_at": row["last_sent_at"],
        "last_sent_current": (row["last_sent_at"] is None
                              or row["last_sent_version"] == row["config_version"]),
    }


def _require_channel(conn, channel_id: str):
    row = conn.execute(
        "SELECT * FROM notification_channels WHERE channel_id=?", (channel_id,)
    ).fetchone()
    if not row:
        raise HTTPException(404, detail="Notification channel not found")
    return row


@router.get("/notifications")
def list_notifications(db: SQLiteManager = Depends(get_db)):
    with db.snapshot() as conn:
        rows = conn.execute("SELECT * FROM notification_channels ORDER BY created_at ASC").fetchall()
        return {
            "items": [_project_channel(conn, r) for r in rows],
            "global_notifications_enabled": _global_notifications_enabled(conn),
        }


class CreateChannelRequest(BaseModel):
    channel_type: str
    label: str
    config: dict
    enabled: bool = True

@router.post("/notifications", status_code=201)
def create_notification(body: CreateChannelRequest, db: SQLiteManager = Depends(get_db)):
    if body.channel_type != "telegram":
        raise HTTPException(422, detail="Unsupported notification channel type")
    label = body.label.strip()
    if not label:
        raise HTTPException(422, detail="label must not be empty")
    config = _clean_telegram_config(body.config)
    ch_id = f"nc_{secrets.token_hex(8)}"; sec_id = f"sec_{secrets.token_hex(8)}"; now = _now()
    with db.transaction() as conn:
        conn.execute("""INSERT INTO hub_secrets (secret_id, secret_type, secret_key,
            secret_blob, status, created_at, updated_at)
            VALUES (?, 'notification_token', ?, ?, 'active', ?, ?)""",
            (sec_id, f"notification:{ch_id}:credentials", json.dumps(config), now, now))
        conn.execute("""INSERT INTO notification_channels (channel_id, channel_type,
            label, secret_id, enabled, created_at, updated_at) VALUES (?,?,?,?,?,?,?)""",
            (ch_id, body.channel_type, label, sec_id,
             1 if body.enabled else 0, now, now))
        return _project_channel(conn, _require_channel(conn, ch_id))


class GlobalNotifRequest(BaseModel):
    enabled: bool

@router.patch("/notifications/global")
def patch_global_notifications(body: GlobalNotifRequest, db: SQLiteManager = Depends(get_db)):
    conn = db.get_connection()
    updated = conn.execute(
        "UPDATE hub_settings SET value_json=?, updated_at=? "
        "WHERE setting_key='global_notifications_enabled'",
        (json.dumps(body.enabled), _now()),
    ).rowcount
    if not updated:
        # The row is seeded on first boot. If it is somehow absent, reporting
        # the requested value would claim a gate change that never happened.
        raise HTTPException(404, detail="global_notifications_enabled is not seeded")
    return {"global_notifications_enabled": body.enabled}


class PatchChannelRequest(BaseModel):
    label: str | None = None
    enabled: bool | None = None
    config: dict | None = None

@router.patch("/notifications/{channel_id}")
def patch_notification(channel_id: str, body: PatchChannelRequest, db: SQLiteManager = Depends(get_db)):
    """Update channel metadata and/or replace its credentials.

    Credentials are write-only, so `config` is a COMPLETE replacement object —
    the caller can never read the old secret to merge against it. The secret
    row is updated in place inside the same transaction as the metadata: the
    channel keeps its identity (channel_id, created_at, last_sent_at) and is
    never momentarily left without a valid credential. A rejected or failed
    replacement leaves the old credential serving.
    """
    updates = body.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(422, detail="Empty body")
    config = None
    if "config" in updates:
        replacement = updates.pop("config")
        if replacement is None:
            raise HTTPException(422, detail="config must be an object")
        config = _clean_telegram_config(replacement)

    if "label" in updates:
        label = updates["label"]
        if label is None or not str(label).strip():
            raise HTTPException(422, detail="label must not be empty")
        updates["label"] = str(label).strip()
    if "enabled" in updates:
        updates["enabled"] = 1 if updates["enabled"] else 0

    now = _now()
    with channel_lock(channel_id), db.transaction() as txn:
        row = _require_channel(txn, channel_id)
        if config is not None:
            if row["channel_type"] != "telegram":
                raise HTTPException(422, detail="Unsupported channel type")
            secret_id = row["secret_id"]
            blob = json.dumps(config)
            if secret_id:
                txn.execute(
                    "UPDATE hub_secrets SET secret_blob=?, status='active', updated_at=? "
                    "WHERE secret_id=?",
                    (blob, now, secret_id),
                )
            else:
                # A channel whose secret was detached (ON DELETE SET NULL).
                # Re-link one under the channel's canonical secret_key.
                secret_id = f"sec_{secrets.token_hex(8)}"
                txn.execute(
                    """INSERT INTO hub_secrets (secret_id, secret_type, secret_key,
                       secret_blob, status, created_at, updated_at)
                       VALUES (?, 'notification_token', ?, ?, 'active', ?, ?)
                       ON CONFLICT(secret_key) DO UPDATE SET
                           secret_blob=excluded.secret_blob,
                           status='active',
                           updated_at=excluded.updated_at""",
                    (secret_id, f"notification:{channel_id}:credentials", blob, now, now),
                )
                linked = txn.execute(
                    "SELECT secret_id FROM hub_secrets WHERE secret_key=?",
                    (f"notification:{channel_id}:credentials",),
                ).fetchone()
                updates["secret_id"] = linked["secret_id"]
        updates["updated_at"] = now
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        txn.execute(
            f"UPDATE notification_channels SET {set_clause} WHERE channel_id=?",
            list(updates.values()) + [channel_id],
        )

        return _project_channel(txn, _require_channel(txn, channel_id))

@router.delete("/notifications/{channel_id}", status_code=204)
def delete_notification(channel_id: str, db: SQLiteManager = Depends(get_db)):
    with channel_lock(channel_id), db.transaction() as conn:
        row = conn.execute("SELECT secret_id FROM notification_channels WHERE channel_id=?", (channel_id,)).fetchone()
        if not row: raise HTTPException(404)
        conn.execute("DELETE FROM notification_channels WHERE channel_id=?", (channel_id,))
        if row["secret_id"]:
            conn.execute("DELETE FROM hub_secrets WHERE secret_id=?", (row["secret_id"],))


class TestChannelRequest(BaseModel):
    config_version: StrictInt


@router.post("/notifications/{channel_id}/test")
def test_notification(channel_id: str, db: SQLiteManager = Depends(get_db),
                      body: TestChannelRequest | None = None):
    """An explicit test still bypasses the global and per-channel switches.

    Bind its target and register the attempt together. Legacy callers without
    a body explicitly test the configuration current at the time of the POST.
    """
    attempt = secrets.token_hex(16)
    with db.transaction() as conn:
        row = conn.execute("""
            SELECT nc.config_version, hs.status, hs.secret_blob
            FROM notification_channels nc
            LEFT JOIN hub_secrets hs ON nc.secret_id = hs.secret_id
            WHERE nc.channel_id = ? AND nc.channel_type = 'telegram'
        """, (channel_id,)).fetchone()
        if not row:
            raise HTTPException(404, detail="Notification channel not found")
        version = row["config_version"]
        if body is not None and body.config_version != version:
            raise HTTPException(409, detail="Channel configuration changed")
        conn.execute("UPDATE notification_channels SET last_test_id=? WHERE channel_id=?",
                     (attempt, channel_id))
        config = active_telegram_config(row["status"], row["secret_blob"])

    def result(success, message):
        return {"channel_id": channel_id, "config_version": version, "test_id": attempt,
                "success": success, "message": message}

    if config is None:
        return result(False, "Not configured")
    try:
        from urllib.request import Request, urlopen
        url = f"https://api.telegram.org/bot{config['bot_token']}/sendMessage"
        data = json.dumps({"chat_id": config["chat_id"], "text": "NodeGarden test"}).encode()
        req = Request(url, data=data, headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=10) as resp:
            resp.read()
    except Exception:
        # A transport exception can contain the URL, request or response.
        log.warning("Telegram test failed for channel %s", channel_id)
        return result(False, "Send failed")

    # No transaction or channel lock during the external call. The target
    # and attempt can both have changed, including within the same second.
    updated = conn.execute("""
        UPDATE notification_channels
        SET last_sent_at=?, last_sent_version=config_version
        WHERE channel_id=? AND config_version=? AND last_test_id=?
    """, (_now(), channel_id, version, attempt))
    if not updated.rowcount:
        return result(False, "Test superseded")
    return result(True, "Sent")


# ── Camera media storage ───────────────────────────────────────

@router.get("/media-storage")
def get_media_storage(db: SQLiteManager = Depends(get_db)):
    """Hub-wide logical Camera media usage.

    Logical, not filesystem: it sums what the product considers stored, so the
    number matches what a grower can still open. Snapshots count only while
    fetch_status='stored' (fetch_failed never had bytes; pruned/deleted no
    longer do); timelapses only while render_status='completed' (a failed or
    in-flight render owns no published MP4).

    Deliberately NOT scoped to a registration generation: media retained from
    an earlier generation still occupies NodeGarden storage, and a summary
    that hides it would understate the truth.

    Since Camera media follows the logical node's reinstall lineage, this
    total and the per-node totals now agree on membership rather than
    contradicting each other: everything counted here is media some node's
    Camera surface can list, open and delete. The one deliberate exception is
    media belonging to a previous logical node after a reassociation — the new
    node must never count or reach it, and it is still really on disk, so it
    is still counted here. See docs/CAMERA_RUNTIME_CONTRACT.md.

    There is no disk capacity here. The hub cannot see free space it does not
    measure, so it does not guess — no free/total/percent, no days-to-full.
    """
    conn = db.get_connection()
    snap = conn.execute(
        """
        SELECT COUNT(*) AS cnt, COALESCE(SUM(file_size), 0) AS total_bytes
        FROM camera_snapshots WHERE fetch_status = 'stored'
        """
    ).fetchone()
    tl = conn.execute(
        """
        SELECT COUNT(*) AS cnt, COALESCE(SUM(file_size), 0) AS total_bytes
        FROM timelapse_assets WHERE render_status = 'completed'
        """
    ).fetchone()
    snap_bytes = snap["total_bytes"]
    tl_bytes = tl["total_bytes"]
    return {
        "snapshot_count": snap["cnt"],
        "snapshot_storage_bytes": snap_bytes,
        "timelapse_count": tl["cnt"],
        "timelapse_storage_bytes": tl_bytes,
        "total_media_bytes": snap_bytes + tl_bytes,
        "calculated_at": _now(),
    }


# ── Broker Credentials ─────────────────────────────────────────

@router.get("/broker")
def list_broker_credentials(db: SQLiteManager = Depends(get_db)):
    conn = db.get_connection()
    rows = conn.execute("""SELECT role, username, status, created_at FROM broker_credentials
        WHERE status='active' ORDER BY role ASC""").fetchall()
    return {"items": [{"role": r["role"], "username": r["username"],
                        "status": r["status"], "created_at": r["created_at"]} for r in rows]}

class RotateRequest(BaseModel):
    role: str

@router.post("/broker/rotate")
def rotate_broker_credential(body: RotateRequest, db: SQLiteManager = Depends(get_db)):
    """Rotate a broker credential across every representation at once.

    Operator capability, NOT an Alpha Settings product control: the Alpha UI
    shows broker credential status only. `node_shared` rotation costs a
    fleet-wide re-flash and the running broker does not honour it until it
    restarts, so it stays out of the product surface until a guided recovery
    journey exists. The implementation and its tests stay.

    One rotation must move all three representations to the same new
    credential state, or none of them:
      hub_secrets.secret_blob        canonical plaintext (flashed to nodes)
      broker_credentials.password_hash   derived mosquitto_passwd hash
      Mosquitto password_file        regenerated by init from the plaintext

    The hash is computed BEFORE the transaction opens, so a mosquitto_passwd
    failure aborts with nothing written rather than leaving the store half
    rotated. Mosquitto keeps serving the OLD credential until the operator
    restarts it (Phase 1: no Docker socket for FastAPI), so the response
    reports that explicitly instead of implying the rotation is already live.
    """
    if body.role not in ("node_shared", "hub_internal"):
        raise HTTPException(422, detail="role must be node_shared or hub_internal")
    conn = db.get_connection()
    current = conn.execute("SELECT * FROM broker_credentials WHERE role=? AND status='active'", (body.role,)).fetchone()
    if not current: raise HTTPException(404)

    username = current["username"]
    new_pw = _generate_password()
    now = _now()
    cred_id = f"cred_{secrets.token_hex(8)}"

    # Derive the broker representation first — no DB write may happen
    # unless we can produce the matching hash.
    try:
        _check_mosquitto_passwd_available()
        new_hash = _compute_mosquitto_hash(username, new_pw)
    except MosquittoPasswdMissingError as e:
        raise HTTPException(503, detail=str(e))
    except Exception:
        # Never surface subprocess output — it can echo the password.
        log.exception("Rotation failed while deriving the broker hash")
        raise HTTPException(500, detail="Failed to derive broker credential; nothing was changed")

    secret_key = secret_key_for_role(body.role)
    with db.transaction() as txn:
        txn.execute("DELETE FROM broker_credentials WHERE role=? AND status='active'", (body.role,))
        txn.execute("""INSERT INTO broker_credentials (broker_credential_id, role, username,
            password_hash, status, created_at, updated_at) VALUES (?,?,?,?,'active',?,?)""",
            (cred_id, body.role, username, new_hash, now, now))
        # Canonical plaintext — what the flash config blob provisions to nodes.
        updated = txn.execute(
            """UPDATE hub_secrets SET secret_blob=?, updated_at=?
               WHERE secret_key=? AND status='active'""",
            (new_pw, now, secret_key)).rowcount
        if not updated:
            txn.execute("""INSERT INTO hub_secrets (secret_id, secret_key, secret_type,
                secret_blob, label, status, created_at, updated_at)
                VALUES (?,?,'mqtt_password',?,?,'active',?,?)""",
                (f"sec_{secrets.token_hex(8)}", secret_key, new_pw,
                 f"MQTT password for {body.role} ({username})", now, now))

    # Best effort: refresh the password_file if this deployment gives the
    # hub access to it. Never fatal — init regenerates it on the next start.
    password_file_written = _try_regenerate_password_file(db)

    result = {"role": body.role, "username": username, "status": "active",
              "previous_status": "rotated", "created_at": now,
              "broker_restart_required": True,
              "password_file_regenerated": password_file_written}
    result["message"] = (
        "Credential rotated in the hub store. Mosquitto still serves the "
        "previous credential until it is restarted"
        + ("" if password_file_written else " (init regenerates the password file on the next stack start)")
        + "."
    )
    if body.role == "node_shared":
        result["warning"] = "All nodes must be re-flashed. Existing nodes will lose MQTT connectivity."
    return result


def _try_regenerate_password_file(db: SQLiteManager) -> bool:
    """Regenerate the Mosquitto password_file if this hub can reach it.

    In the shipped Compose topology only the init container mounts the
    Mosquitto config directory, so this is normally a no-op and the file is
    rebuilt by init on the next start. Returns True only if it was written.
    """
    path = os.environ.get("MOSQUITTO_PASSWORD_FILE")
    if not path:
        return False
    try:
        from ..init.mosquitto import generate_password_file
        generate_password_file(db._db_path, path)
        return True
    except Exception:
        log.warning("Could not regenerate the Mosquitto password file at %s; "
                    "init will rebuild it on the next start", path, exc_info=True)
        return False


# ══════════════════════════════════════════════════════════════
# /{setting_key} routes LAST (parameterized → catches everything)
# ══════════════════════════════════════════════════════════════

def _project_setting(row) -> dict:
    """One stored setting, reported as it actually is.

    A value that predates the current validator is shown, not rewritten:
    reading a setting must never mutate user state. It is flagged instead, so
    the surface can say "this stored value is no longer supported" rather than
    presenting it as a working choice. The only cure is a new PATCH.
    """
    value = json.loads(row["value_json"])
    projection = {
        "setting_key": row["setting_key"],
        "value": value,
        "description": row["description"],
        "updated_at": row["updated_at"],
    }
    spec = USER_CONFIGURABLE_SETTINGS.get(row["setting_key"])
    if spec is not None and not spec.validate(value):
        projection["unsupported_value"] = True
    return projection


@router.get("")
def list_settings(db: SQLiteManager = Depends(get_db)):
    conn = db.get_connection()
    rows = conn.execute("SELECT * FROM hub_settings ORDER BY setting_key ASC").fetchall()
    return {"items": [_project_setting(r) for r in rows]}

@router.get("/{setting_key}")
def get_setting(setting_key: str, db: SQLiteManager = Depends(get_db)):
    conn = db.get_connection()
    r = conn.execute("SELECT * FROM hub_settings WHERE setting_key = ?", (setting_key,)).fetchone()
    if not r: raise HTTPException(404)
    return _project_setting(r)

class PatchSettingRequest(BaseModel):
    value: int | float | str | bool
    expected_value: StrictInt | None = None


# Media retention is enforced by the daily RetentionPruner pass, not by this
# request. Saying "immediately" would be a lie a user could check.
_RETENTION_MEDIA = {
    "snapshot_retention_days": ("Snapshot", "snapshots"),
    "timelapse_retention_days": ("Timelapse", "timelapses"),
}


def _retention_warning(setting_key: str, old_value: int, new_value: int) -> str:
    noun, plural = _RETENTION_MEDIA[setting_key]
    return (
        f"{noun} retention was reduced from {old_value} to {new_value} days. "
        f"Stored {plural} older than {new_value} days become eligible for "
        "deletion and may be removed during the next cleanup cycle (the hub "
        f"prunes media about once a day). Deleted {plural} cannot be recovered."
    )


@router.patch("/{setting_key}")
def patch_setting(setting_key: str, body: PatchSettingRequest, db: SQLiteManager = Depends(get_db)):
    if setting_key in SETUP_MANAGED_SETTINGS:
        raise HTTPException(
            405,
            detail=f"{setting_key} {SETUP_MANAGED_SETTINGS[setting_key]}",
        )
    if setting_key in INTERNAL_SETTINGS:
        # Refusing beats accepting: storing the write would report success for
        # a change no runtime consumer will ever read.
        raise HTTPException(
            405,
            detail=(
                f"{setting_key} is not user-configurable — "
                f"{INTERNAL_SETTINGS[setting_key]}"
            ),
        )
    conn = db.get_connection()
    row = conn.execute("SELECT * FROM hub_settings WHERE setting_key = ?", (setting_key,)).fetchone()
    if not row: raise HTTPException(404)
    spec = USER_CONFIGURABLE_SETTINGS.get(setting_key)
    if spec is None:
        # Seeded but never claimed by the product contract. It stays invisible
        # and unwritable until someone decides it is a control.
        raise HTTPException(
            405, detail=f"{setting_key} is not a user-configurable setting"
        )
    if not spec.validate(body.value):
        raise HTTPException(
            422, detail=f"Invalid value for {setting_key}: {spec.constraint}"
        )
    now = _now()
    result = {}
    update = "UPDATE hub_settings SET value_json=?, updated_at=? WHERE setting_key=?"
    params = (json.dumps(body.value), now, setting_key)
    if setting_key in MEDIA_RETENTION_KEYS:
        # Even an apparent extension can shorten a concurrently increased period.
        # Match the exact stored JSON in the UPDATE so a writer between the
        # SELECT and this statement cannot invalidate the user's decision.
        expected = body.expected_value
        if expected is None:
            raise HTTPException(422, detail="Media retention requires expected_value")
        previous = json.loads(row["value_json"])
        if type(previous) is not int or previous != expected:
            raise HTTPException(409, detail="Stored retention period changed")
        changed = conn.execute(update + " AND value_json=?", (*params, row["value_json"]))
        if changed.rowcount != 1:
            raise HTTPException(409, detail="Stored retention period changed")
        if body.value < expected:
            result["warning"] = _retention_warning(setting_key, expected, body.value)
    else:
        conn.execute(update, params)
    result.update({"setting_key": setting_key, "value": body.value, "description": row["description"], "updated_at": now})
    return result

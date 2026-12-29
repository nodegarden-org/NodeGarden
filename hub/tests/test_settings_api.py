"""The Settings API contract: what a user may change, and what changing it costs.

Settings is the one surface where a stored value is a promise about runtime
behaviour. These tests hold that promise from both ends:

  * nothing outside the frozen Alpha inventory is writable, so a seeded row can
    never quietly become a product control;
  * every writable value is strictly typed at the API edge — `true` is not 1,
    `"30"` is not 30 — because the frontend is not the validator;
  * shortening media retention returns a warning that matches what the pruner
    actually does, on the schedule it actually runs;
  * credential material goes in and never comes back out.

Media side effects are exercised against temporary databases and temporary
media roots only. Nothing here can reach real garden data.
"""

import json
import logging
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI

from nodegarden.api.deps import get_db
from nodegarden.api.errors import install_error_handlers
from nodegarden.camera.retention import RetentionPruner
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.settings.api import router as settings_router
from nodegarden.settings.contract import (
    INTERNAL_SETTINGS,
    SETUP_MANAGED_SETTINGS,
    TIMELAPSE_RESOLUTIONS,
    USER_CONFIGURABLE_SETTINGS,
)
from test_journal_api import ASGITestClient


NOW = datetime.now(timezone.utc)
SENTINEL_TOKEN = "111111:SENTINEL-bot-token-must-never-be-echoed"
SENTINEL_CHAT = "-100SENTINELCHAT"


def iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def db(tmp_path) -> SQLiteManager:
    path = str(tmp_path / "settings.db")
    run_migrations(path)
    run_seed(path)
    return SQLiteManager(path)


@pytest.fixture
def client(db):
    app = install_error_handlers(FastAPI())
    app.include_router(settings_router)
    app.dependency_overrides[get_db] = lambda: db
    with ASGITestClient(app) as c:
        yield c


def stored(db: SQLiteManager, key: str):
    row = db.get_connection().execute(
        "SELECT value_json FROM hub_settings WHERE setting_key = ?", (key,)
    ).fetchone()
    return None if row is None else json.loads(row["value_json"])


def insert_node(db: SQLiteManager, node_id: str, generation: str | None = None) -> None:
    # nodes.registration_generation is UNIQUE — each node needs its own.
    generation = generation or f"gen_{node_id}"
    now = iso(NOW)
    conn = db.get_connection()
    conn.execute(
        "INSERT OR IGNORE INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (now, now),
    )
    conn.execute(
        """INSERT INTO nodes (node_id, name, garden_id, provisioning_state,
           has_camera, registration_generation, discovered_at, created_at, updated_at)
           VALUES (?, ?, 'g1', 'provisioned', 1, ?, ?, ?, ?)""",
        (node_id, node_id, generation, now, now, now),
    )


def insert_snapshot(
    db: SQLiteManager,
    snapshot_id: str,
    node_id: str,
    *,
    status: str = "stored",
    size: int | None = 1000,
    captured_at: datetime | None = None,
    file_path: str | None = "/tmp/does-not-need-to-exist.jpg",
    generation: str = "gen_1",
) -> None:
    when = iso(captured_at or NOW)
    db.get_connection().execute(
        """INSERT INTO camera_snapshots (snapshot_id, node_id, trigger_type,
           fetch_status, file_path, file_size, stored_at, last_error,
           captured_at, generation_id, created_at)
           VALUES (?,?,'scheduled',?,?,?,?,?,?,?,?)""",
        (
            snapshot_id, node_id, status,
            file_path if status == "stored" else None,
            size if status == "stored" else None,
            when if status == "stored" else None,
            "fetch failed" if status == "fetch_failed" else None,
            when, generation, when,
        ),
    )


def insert_timelapse(
    db: SQLiteManager,
    timelapse_id: str,
    node_id: str,
    *,
    status: str = "completed",
    size: int | None = 5000,
    created_at: datetime | None = None,
    file_path: str | None = "/tmp/does-not-need-to-exist.mp4",
    generation: str = "gen_1",
) -> None:
    when = iso(created_at or NOW)
    completed = status == "completed"
    db.get_connection().execute(
        """INSERT INTO timelapse_assets (timelapse_id, node_id, time_range_start,
           time_range_end, file_path, file_size, render_status, generation_id,
           created_at, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (
            timelapse_id, node_id,
            iso(NOW - timedelta(days=400)), iso(NOW),
            file_path if completed else None,
            size if completed else None,
            status, generation, when, when,
        ),
    )


def create_channel(client, label="Grow Room", token=SENTINEL_TOKEN, chat=SENTINEL_CHAT,
                   enabled=True):
    return client.post(
        "/api/settings/notifications",
        json={
            "channel_type": "telegram",
            "label": label,
            "enabled": enabled,
            "config": {"bot_token": token, "chat_id": chat},
        },
    )


# ══════════════════════════════════════════════════════════════
# The product-surface inventory itself
# ══════════════════════════════════════════════════════════════

def test_alpha_product_surface_inventory_is_explicit():
    """The frozen Alpha inventory, asserted key by key.

    This is the gate that stops a newly seeded backend key from drifting into
    the product surface. Adding one to hub_settings does nothing; adding one
    here is a deliberate product decision, and this test is where it is made.
    """
    assert set(USER_CONFIGURABLE_SETTINGS) == {
        "global_notifications_enabled",
        "snapshot_retention_days",
        "timelapse_retention_days",
        "timelapse_fps",
        "timelapse_resolution",
        "offline_grace_seconds",
        "multiplier",
        "calibration_timeout_seconds",
    }
    assert set(INTERNAL_SETTINGS) == {
        "retention_days_raw",
        "retention_days_downsampled",
        "ntp_sync_interval_wired",
        "ntp_sync_interval_battery",
    }
    assert set(SETUP_MANAGED_SETTINGS) == {"first_run_completed_at"}

    # The three categories are disjoint: a key has exactly one status.
    categories = [
        set(USER_CONFIGURABLE_SETTINGS),
        set(INTERNAL_SETTINGS),
        set(SETUP_MANAGED_SETTINGS),
    ]
    for i, first in enumerate(categories):
        for second in categories[i + 1:]:
            assert not first & second

    assert {s.surface for s in USER_CONFIGURABLE_SETTINGS.values()} == {
        "standard", "advanced"
    }


def test_every_seeded_key_is_categorised(db):
    """No seeded row may be uncategorised — that is how a control appears by accident."""
    rows = db.get_connection().execute(
        "SELECT setting_key FROM hub_settings"
    ).fetchall()
    known = (
        set(USER_CONFIGURABLE_SETTINGS)
        | set(INTERNAL_SETTINGS)
        | set(SETUP_MANAGED_SETTINGS)
    )
    uncategorised = {r["setting_key"] for r in rows} - known
    assert not uncategorised, (
        f"seeded but not in the Settings product contract: {sorted(uncategorised)}"
    )


def test_a_newly_seeded_key_is_not_writable(db, client):
    """A future backend key stays inert until someone puts it in the contract."""
    now = iso(NOW)
    db.get_connection().execute(
        "INSERT INTO hub_settings VALUES ('future_experiment', '5', 'later', ?, ?)",
        (now, now),
    )
    assert client.get("/api/settings/future_experiment").status_code == 200
    response = client.patch("/api/settings/future_experiment", json={"value": 9})
    assert response.status_code == 405
    assert stored(db, "future_experiment") == 5


# ══════════════════════════════════════════════════════════════
# Strict typing and bounds, every user-configurable setting
# ══════════════════════════════════════════════════════════════

INTEGER_SETTINGS = {
    "snapshot_retention_days": (7, 365),
    "timelapse_retention_days": (7, 3650),
    "timelapse_fps": (1, 60),
    "offline_grace_seconds": (30, 600),
    "multiplier": (1, 10),
    "calibration_timeout_seconds": (60, 1800),
}

RETENTION_KEYS = ("snapshot_retention_days", "timelapse_retention_days")


def integer_patch(db, key, value):
    if key in RETENTION_KEYS:
        return {"value": value, "expected_value": stored(db, key)}
    return {"value": value}


@pytest.mark.parametrize("key,bounds", sorted(INTEGER_SETTINGS.items()))
def test_integer_setting_accepts_its_bounds(client, db, key, bounds):
    low, high = bounds
    for value in (low, high):
        response = client.patch(f"/api/settings/{key}", json=integer_patch(db, key, value))
        assert response.status_code == 200, response.json()
        assert response.json()["value"] == value
        assert stored(db, key) == value


@pytest.mark.parametrize("key,bounds", sorted(INTEGER_SETTINGS.items()))
def test_integer_setting_rejects_out_of_range(client, db, key, bounds):
    low, high = bounds
    before = stored(db, key)
    for value in (low - 1, high + 1):
        response = client.patch(f"/api/settings/{key}", json=integer_patch(db, key, value))
        assert response.status_code == 422, (key, value, response.json())
    assert stored(db, key) == before


@pytest.mark.parametrize("key", sorted(INTEGER_SETTINGS))
@pytest.mark.parametrize(
    "bad", [True, False, "30", "banana", 30.5, 30.0, [1], {"v": 1}]
)
def test_integer_setting_rejects_look_alikes(client, db, key, bad):
    """Python's bool is an int subclass — `true` must not survive as 1."""
    before = stored(db, key)
    response = client.patch(f"/api/settings/{key}", json=integer_patch(db, key, bad))
    assert response.status_code == 422, (key, bad, response.json())
    assert stored(db, key) == before


@pytest.mark.parametrize("bad", [1, 0, "true", "yes", 1.0])
def test_global_notifications_rejects_non_bool(client, db, bad):
    before = stored(db, "global_notifications_enabled")
    assert client.patch(
        "/api/settings/global_notifications_enabled", json={"value": bad}
    ).status_code == 422
    assert stored(db, "global_notifications_enabled") == before


def test_global_notifications_accepts_bool(client, db):
    assert client.patch(
        "/api/settings/global_notifications_enabled", json={"value": False}
    ).status_code == 200
    assert stored(db, "global_notifications_enabled") is False


def test_unknown_setting_key_is_404(client):
    assert client.get("/api/settings/not_a_setting").status_code == 404
    assert client.patch(
        "/api/settings/not_a_setting", json={"value": 1}
    ).status_code == 404


def test_null_value_is_rejected(client):
    assert client.patch(
        "/api/settings/timelapse_fps", json={"value": None}
    ).status_code == 422


# ══════════════════════════════════════════════════════════════
# Timelapse retention — the Pass-1 P0
# ══════════════════════════════════════════════════════════════

@pytest.mark.parametrize("bad", [0, -1, -5, True, False, "30", "banana", 30.5, 3651])
def test_timelapse_retention_rejects_every_probe_defect(client, db, bad):
    """The probe stored 0, negatives, `true` and arbitrary strings. None survive."""
    assert client.patch(
        "/api/settings/timelapse_retention_days", json={"value": bad, "expected_value": 365}
    ).status_code == 422
    assert stored(db, "timelapse_retention_days") == 365


def test_timelapse_retention_has_no_forever_sentinel(client):
    """No magic 0/-1 means "keep forever" — an unset value must never read as infinite."""
    for sentinel in (0, -1):
        assert client.patch(
            "/api/settings/timelapse_retention_days", json={"value": sentinel, "expected_value": 365}
        ).status_code == 422


def test_timelapse_retention_seed_default_is_365(db):
    assert stored(db, "timelapse_retention_days") == 365


def test_snapshot_retention_seed_default_is_90(db):
    assert stored(db, "snapshot_retention_days") == 90


# ══════════════════════════════════════════════════════════════
# Retention warning contract
# ══════════════════════════════════════════════════════════════

@pytest.mark.parametrize(
    "key,old,new,noun",
    [
        ("snapshot_retention_days", 90, 30, "snapshots"),
        ("timelapse_retention_days", 365, 30, "timelapses"),
    ],
)
def test_shortening_retention_warns_truthfully(client, key, old, new, noun):
    response = client.patch(f"/api/settings/{key}", json={"value": new, "expected_value": old})
    assert response.status_code == 200
    warning = response.json()["warning"]

    assert str(old) in warning and str(new) in warning
    assert noun in warning
    assert "cleanup cycle" in warning
    assert "cannot be recovered" in warning
    # The pruner runs daily. Claiming otherwise is a lie the user can check.
    assert "immediately" not in warning.lower()


@pytest.mark.parametrize(
    "key,increased", [("snapshot_retention_days", 180), ("timelapse_retention_days", 730)]
)
def test_increasing_retention_carries_no_destructive_warning(client, db, key, increased):
    response = client.patch(f"/api/settings/{key}", json=integer_patch(db, key, increased))
    assert response.status_code == 200
    assert "warning" not in response.json()


@pytest.mark.parametrize(
    "key,same", [("snapshot_retention_days", 90), ("timelapse_retention_days", 365)]
)
def test_unchanged_retention_carries_no_destructive_warning(client, key, same):
    response = client.patch(f"/api/settings/{key}", json={"value": same, "expected_value": same})
    assert response.status_code == 200
    assert "warning" not in response.json()


@pytest.mark.parametrize("key", RETENTION_KEYS)
def test_retention_stale_extension_cannot_shorten_history(client, db, key):
    path = f"/api/settings/{key}"
    original = stored(db, key)
    if original != 90:
        assert client.patch(path, json={"value": 90, "expected_value": original}).status_code == 200

    # A reads 90, then B commits 365 before A submits its apparent extension.
    seen = client.get(path).json()["value"]
    assert seen == 90
    assert client.patch(path, json={"value": 365, "expected_value": seen}).status_code == 200
    before = client.get(path).json()
    stale = client.patch(path, json={"value": 180, "expected_value": seen})
    assert stale.status_code == 409
    assert client.get(path).json() == before
    assert stored(db, key) == 365

    # A new decision for the actual reduction is valid.
    accepted = client.patch(path, json={"value": 180, "expected_value": 365})
    assert accepted.status_code == 200
    assert "365 to 180" in accepted.json()["warning"]
    assert stored(db, key) == 180


@pytest.mark.parametrize("key", RETENTION_KEYS)
def test_retention_compare_and_write_is_atomic(db, key, tmp_path):
    """A second connection commits after the route read but before its UPDATE."""
    from fastapi import HTTPException
    from nodegarden.settings.api import PatchSettingRequest, patch_setting

    seen = stored(db, key)
    winner = seen * 2
    other = SQLiteManager(str(tmp_path / "settings.db"))
    conn = db.get_connection()

    def intervene(statement):
        if statement.startswith("UPDATE hub_settings "):
            other.get_connection().execute(
                "UPDATE hub_settings SET value_json=? WHERE setting_key=?",
                (json.dumps(winner), key),
            )

    conn.set_trace_callback(intervene)
    try:
        with pytest.raises(HTTPException) as refused:
            patch_setting(key, PatchSettingRequest(value=seen + 1, expected_value=seen), db)
        assert refused.value.status_code == 409
        assert stored(db, key) == winner
    finally:
        conn.set_trace_callback(None)
        other.close()


@pytest.mark.parametrize("key", RETENTION_KEYS)
def test_retention_requires_explicit_integer_baseline(client, db, key):
    path = f"/api/settings/{key}"
    previous = stored(db, key)
    assert client.patch(path, json={"value": 30}).status_code == 422
    for bad in (None, True, str(previous), float(previous)):
        assert client.patch(path, json={"value": 30, "expected_value": bad}).status_code == 422
    assert stored(db, key) == previous


def test_non_media_settings_never_warn(client):
    for key, value in (
        ("offline_grace_seconds", 30),
        ("multiplier", 1),
        ("calibration_timeout_seconds", 60),
        ("timelapse_fps", 12),
    ):
        response = client.patch(f"/api/settings/{key}", json={"value": value})
        assert response.status_code == 200
        assert "warning" not in response.json(), key


# ══════════════════════════════════════════════════════════════
# Retention side effects, against temporary media only
# ══════════════════════════════════════════════════════════════

@pytest.fixture
def media_root(tmp_path) -> Path:
    root = tmp_path / "media"
    root.mkdir()
    return root


def _stored_snapshot_file(db, media_root, snapshot_id, node_id, age_days):
    path = media_root / f"{snapshot_id}.jpg"
    path.write_bytes(b"\xff\xd8\xff\xdb" + b"x" * 100)
    insert_snapshot(
        db, snapshot_id, node_id,
        captured_at=NOW - timedelta(days=age_days),
        file_path=str(path),
    )
    return path


def _completed_timelapse_file(db, media_root, timelapse_id, node_id, age_days):
    path = media_root / f"{timelapse_id}.mp4"
    path.write_bytes(b"\x00" * 64)
    insert_timelapse(
        db, timelapse_id, node_id,
        created_at=NOW - timedelta(days=age_days),
        file_path=str(path),
    )
    return path


def test_shortened_snapshot_retention_is_what_the_pruner_uses(client, db, media_root):
    """90 → 30: the warning, the stored value and the pruner all agree."""
    insert_node(db, "cam1")
    old = _stored_snapshot_file(db, media_root, "snap_old", "cam1", age_days=60)
    recent = _stored_snapshot_file(db, media_root, "snap_recent", "cam1", age_days=10)

    # Under the seeded 90-day window neither is eligible.
    assert RetentionPruner(db).prune_once() == {"snapshots": 0, "timelapses": 0}
    assert old.exists() and recent.exists()

    response = client.patch(
        "/api/settings/snapshot_retention_days", json={"value": 30, "expected_value": 90}
    )
    assert response.status_code == 200
    assert "warning" in response.json()
    assert stored(db, "snapshot_retention_days") == 30

    assert RetentionPruner(db).prune_once()["snapshots"] == 1
    assert not old.exists()
    assert recent.exists()
    conn = db.get_connection()
    assert conn.execute(
        "SELECT fetch_status FROM camera_snapshots WHERE snapshot_id='snap_old'"
    ).fetchone()["fetch_status"] == "pruned"
    assert conn.execute(
        "SELECT fetch_status FROM camera_snapshots WHERE snapshot_id='snap_recent'"
    ).fetchone()["fetch_status"] == "stored"


def test_lengthened_snapshot_retention_prunes_nothing(client, db, media_root):
    insert_node(db, "cam1")
    old = _stored_snapshot_file(db, media_root, "snap_old", "cam1", age_days=60)

    response = client.patch(
        "/api/settings/snapshot_retention_days", json={"value": 180, "expected_value": 90}
    )
    assert response.status_code == 200
    assert "warning" not in response.json()

    assert RetentionPruner(db).prune_once()["snapshots"] == 0
    assert old.exists()


def test_shortened_timelapse_retention_is_what_the_pruner_uses(client, db, media_root):
    """365 → 30: the setting the probe proved unvalidated now drives real deletion."""
    insert_node(db, "cam1")
    old = _completed_timelapse_file(db, media_root, "tl_old", "cam1", age_days=200)
    recent = _completed_timelapse_file(db, media_root, "tl_recent", "cam1", age_days=5)

    assert RetentionPruner(db).prune_once()["timelapses"] == 0
    assert old.exists() and recent.exists()

    response = client.patch(
        "/api/settings/timelapse_retention_days", json={"value": 30, "expected_value": 365}
    )
    assert response.status_code == 200
    assert "warning" in response.json()

    assert RetentionPruner(db).prune_once()["timelapses"] == 1
    assert not old.exists()
    assert recent.exists()
    assert db.get_connection().execute(
        "SELECT COUNT(*) AS c FROM timelapse_assets WHERE timelapse_id='tl_old'"
    ).fetchone()["c"] == 0


def test_lengthened_timelapse_retention_prunes_nothing(client, db, media_root):
    insert_node(db, "cam1")
    old = _completed_timelapse_file(db, media_root, "tl_old", "cam1", age_days=400)

    response = client.patch(
        "/api/settings/timelapse_retention_days", json={"value": 3650, "expected_value": 365}
    )
    assert response.status_code == 200
    assert "warning" not in response.json()

    assert RetentionPruner(db).prune_once()["timelapses"] == 0
    assert old.exists()


def test_rejected_retention_value_never_reaches_the_pruner(client, db, media_root):
    """A refused write must leave both the stored value and the media untouched."""
    insert_node(db, "cam1")
    old = _completed_timelapse_file(db, media_root, "tl_old", "cam1", age_days=200)

    for bad in (0, -5, True, "30", 30.5):
        assert client.patch(
            "/api/settings/timelapse_retention_days", json={"value": bad, "expected_value": 365}
        ).status_code == 422

    assert stored(db, "timelapse_retention_days") == 365
    assert RetentionPruner(db).prune_once()["timelapses"] == 0
    assert old.exists()


# ══════════════════════════════════════════════════════════════
# Timelapse resolution and fps
# ══════════════════════════════════════════════════════════════

@pytest.mark.parametrize("resolution", TIMELAPSE_RESOLUTIONS)
def test_supported_resolutions_are_accepted(client, db, resolution):
    response = client.patch(
        "/api/settings/timelapse_resolution", json={"value": resolution}
    )
    assert response.status_code == 200
    assert stored(db, "timelapse_resolution") == resolution


@pytest.mark.parametrize(
    "bad",
    ["0x0", "3840x2160", "99999x99999", "1280X720", "1280 x 720", "640x481",
     "", "banana", 720, True],
)
def test_unsupported_resolutions_are_rejected(client, db, bad):
    """Regex-valid is not renderer-valid. No stored value may hit the fallback."""
    assert client.patch(
        "/api/settings/timelapse_resolution", json={"value": bad}
    ).status_code == 422
    assert stored(db, "timelapse_resolution") == "1280x720"


def test_api_resolutions_match_the_renderer_exactly(db, tmp_path):
    """The whitelist and the renderer's accepted set are the same set.

    If these ever diverge, a user could store a value the renderer silently
    replaces — the exact defect this contract exists to prevent.
    """
    from nodegarden.camera.timelapse import TimelapseRenderer

    renderer = TimelapseRenderer(db, str(tmp_path))
    conn = db.get_connection()
    for resolution in TIMELAPSE_RESOLUTIONS:
        conn.execute(
            "UPDATE hub_settings SET value_json=? WHERE setting_key='timelapse_resolution'",
            (json.dumps(resolution),),
        )
        _fps, effective = renderer._settings(conn)
        assert effective == resolution, (
            f"{resolution} passes API validation but the renderer replaces it"
        )


def test_legacy_resolution_is_shown_not_rewritten(db, client):
    """A stored value that predates the whitelist is reported, and flagged."""
    db.get_connection().execute(
        "UPDATE hub_settings SET value_json='\"3840x2160\"' "
        "WHERE setting_key='timelapse_resolution'"
    )

    single = client.get("/api/settings/timelapse_resolution").json()
    assert single["value"] == "3840x2160"
    assert single["unsupported_value"] is True

    listed = {
        i["setting_key"]: i for i in client.get("/api/settings").json()["items"]
    }
    assert listed["timelapse_resolution"]["unsupported_value"] is True
    # Reading must not repair user state behind their back.
    assert stored(db, "timelapse_resolution") == "3840x2160"

    # Correcting it requires choosing a supported value.
    assert client.patch(
        "/api/settings/timelapse_resolution", json={"value": "2560x1440"}
    ).status_code == 422
    assert client.patch(
        "/api/settings/timelapse_resolution", json={"value": "1920x1080"}
    ).status_code == 200
    assert "unsupported_value" not in client.get(
        "/api/settings/timelapse_resolution"
    ).json()


def test_valid_settings_are_not_flagged_unsupported(client):
    for item in client.get("/api/settings").json()["items"]:
        assert "unsupported_value" not in item, item["setting_key"]


def test_fps_keeps_its_full_backend_range_beyond_the_ui_presets(client, db):
    """Standard will offer 12/24/30; the API stays 1–60 and a non-preset survives."""
    for preset in (12, 24, 30):
        assert client.patch(
            "/api/settings/timelapse_fps", json={"value": preset}
        ).status_code == 200

    assert client.patch("/api/settings/timelapse_fps", json={"value": 7}).status_code == 200
    assert stored(db, "timelapse_fps") == 7
    # A non-preset value is valid, so nothing marks it for silent replacement.
    assert "unsupported_value" not in client.get("/api/settings/timelapse_fps").json()


# ══════════════════════════════════════════════════════════════
# Retired keys
# ══════════════════════════════════════════════════════════════

@pytest.mark.parametrize("key", sorted(INTERNAL_SETTINGS))
def test_internal_keys_are_readable_but_not_writable(client, db, key):
    before = stored(db, key)
    assert before is not None

    assert client.get(f"/api/settings/{key}").status_code == 200

    response = client.patch(f"/api/settings/{key}", json={"value": 42})
    assert response.status_code == 405
    assert "not user-configurable" in response.json()["detail"]
    assert stored(db, key) == before


@pytest.mark.parametrize("key", sorted(INTERNAL_SETTINGS))
def test_internal_keys_never_claim_a_destructive_effect(client, key):
    """The old raw-retention warning promised deletion the runtime never performed."""
    response = client.patch(f"/api/settings/{key}", json={"value": 30})
    assert "warning" not in response.json()
    assert "delete" not in json.dumps(response.json()).lower()


def test_setup_managed_key_stays_setup_managed(client, db):
    db.get_connection().execute(
        "UPDATE hub_settings SET value_json='\"x\"' "
        "WHERE setting_key='first_run_completed_at'"
    )
    response = client.patch(
        "/api/settings/first_run_completed_at", json={"value": "2026-01-01T00:00:00Z"}
    )
    assert response.status_code == 405
    assert "/api/setup-state/complete" in response.json()["detail"]
    assert stored(db, "first_run_completed_at") == "x"


# ══════════════════════════════════════════════════════════════
# Notification routes — over real HTTP
# ══════════════════════════════════════════════════════════════

def test_notifications_list_is_empty_and_honest_at_first(client):
    body = client.get("/api/settings/notifications").json()
    assert body == {"items": [], "global_notifications_enabled": True}


def test_create_channel_returns_201_and_projects_configured(client):
    response = create_channel(client)
    assert response.status_code == 201
    body = response.json()
    assert body["channel_type"] == "telegram"
    assert body["label"] == "Grow Room"
    assert body["configured"] is True
    assert body["enabled"] is True
    assert body["last_sent_at"] is None
    assert body["channel_id"].startswith("nc_")


@pytest.mark.parametrize(
    "config",
    [
        {"bot_token": "", "chat_id": "123"},
        {"bot_token": "   ", "chat_id": "123"},
        {"bot_token": "t", "chat_id": ""},
        {"bot_token": "t", "chat_id": "\t\n "},
        {"bot_token": "t"},
        {"chat_id": "123"},
        {},
        {"bot_token": None, "chat_id": "123"},
        {"bot_token": 12345, "chat_id": "123"},
        {"bot_token": "t", "chat_id": 123},
        {"bot_token": "t", "chat_id": "1", "bot_tokn": "typo"},
        {"bot_token": "x" * 513, "chat_id": "1"},
        {"bot_token": "t", "chat_id": "9" * 129},
    ],
)
def test_structurally_unusable_credentials_are_refused(client, config):
    response = client.post(
        "/api/settings/notifications",
        json={"channel_type": "telegram", "label": "T", "config": config},
    )
    assert response.status_code == 422, response.json()
    assert client.get("/api/settings/notifications").json()["items"] == []


def test_credentials_are_stored_trimmed(client, db):
    create_channel(client, token="  " + SENTINEL_TOKEN + "  ", chat="  " + SENTINEL_CHAT + " ")
    blob = db.get_connection().execute(
        "SELECT secret_blob FROM hub_secrets WHERE secret_type='notification_token'"
    ).fetchone()["secret_blob"]
    assert json.loads(blob) == {"bot_token": SENTINEL_TOKEN, "chat_id": SENTINEL_CHAT}


def test_unsupported_channel_type_is_refused(client):
    assert client.post(
        "/api/settings/notifications",
        json={"channel_type": "email", "label": "E", "config": {"to": "a@b.c"}},
    ).status_code == 422


def test_empty_label_is_refused(client):
    assert client.post(
        "/api/settings/notifications",
        json={
            "channel_type": "telegram", "label": "   ",
            "config": {"bot_token": "t", "chat_id": "1"},
        },
    ).status_code == 422


def test_legacy_empty_credentials_never_project_configured(client, db):
    """A row written before structural validation must not read as Configured ✓."""
    now = iso(NOW)
    conn = db.get_connection()
    for suffix, blob in (
        ("empty", json.dumps({"bot_token": "", "chat_id": ""})),
        ("blank", json.dumps({"bot_token": "  ", "chat_id": "5"})),
        ("missing", json.dumps({"chat_id": "5"})),
        ("garbage", "not json at all"),
    ):
        conn.execute(
            """INSERT INTO hub_secrets (secret_id, secret_type, secret_key,
               secret_blob, status, created_at, updated_at)
               VALUES (?, 'notification_token', ?, ?, 'active', ?, ?)""",
            (f"sec_{suffix}", f"notification:nc_{suffix}:credentials", blob, now, now),
        )
        conn.execute(
            """INSERT INTO notification_channels (channel_id, channel_type, label,
               secret_id, enabled, created_at, updated_at)
               VALUES (?, 'telegram', ?, ?, 1, ?, ?)""",
            (f"nc_{suffix}", f"Legacy {suffix}", f"sec_{suffix}", now, now),
        )

    items = client.get("/api/settings/notifications").json()["items"]
    assert len(items) == 4
    assert all(item["configured"] is False for item in items)


def test_revoked_secret_is_not_configured(client, db):
    channel_id = create_channel(client).json()["channel_id"]
    db.get_connection().execute("UPDATE hub_secrets SET status='revoked'")
    items = client.get("/api/settings/notifications").json()["items"]
    assert items[0]["configured"] is False


def test_patch_label_preserves_everything_else(client):
    created = create_channel(client, enabled=False).json()
    response = client.patch(
        f"/api/settings/notifications/{created['channel_id']}",
        json={"label": "Renamed"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["label"] == "Renamed"
    assert body["channel_id"] == created["channel_id"]
    assert body["enabled"] is False
    assert body["configured"] is True


def test_patch_enabled_toggles_only_enabled(client):
    channel_id = create_channel(client).json()["channel_id"]
    off = client.patch(
        f"/api/settings/notifications/{channel_id}", json={"enabled": False}
    ).json()
    assert off["enabled"] is False and off["label"] == "Grow Room"
    on = client.patch(
        f"/api/settings/notifications/{channel_id}", json={"enabled": True}
    ).json()
    assert on["enabled"] is True


def test_patch_empty_body_is_422(client):
    channel_id = create_channel(client).json()["channel_id"]
    assert client.patch(
        f"/api/settings/notifications/{channel_id}", json={}
    ).status_code == 422


def test_patch_unknown_channel_is_404(client):
    assert client.patch(
        "/api/settings/notifications/nc_nope", json={"label": "x"}
    ).status_code == 404


def test_delete_removes_channel_and_secret(client, db):
    channel_id = create_channel(client).json()["channel_id"]
    assert client.delete(f"/api/settings/notifications/{channel_id}").status_code == 204
    assert client.get("/api/settings/notifications").json()["items"] == []
    conn = db.get_connection()
    assert conn.execute(
        "SELECT COUNT(*) AS c FROM hub_secrets WHERE secret_type='notification_token'"
    ).fetchone()["c"] == 0


def test_delete_unknown_channel_is_404(client):
    assert client.delete("/api/settings/notifications/nc_nope").status_code == 404


def test_global_toggle_round_trips(client, db):
    assert client.patch(
        "/api/settings/notifications/global", json={"enabled": False}
    ).json() == {"global_notifications_enabled": False}
    assert stored(db, "global_notifications_enabled") is False
    assert client.get(
        "/api/settings/notifications"
    ).json()["global_notifications_enabled"] is False

    client.patch("/api/settings/notifications/global", json={"enabled": True})
    assert stored(db, "global_notifications_enabled") is True


def test_global_toggle_reports_failure_when_it_wrote_nothing(client, db):
    """A missing row must 404, not echo the requested value back as success."""
    db.get_connection().execute(
        "DELETE FROM hub_settings WHERE setting_key='global_notifications_enabled'"
    )
    assert client.patch(
        "/api/settings/notifications/global", json={"enabled": False}
    ).status_code == 404


def test_global_toggle_does_not_touch_channel_enabled(client):
    channel_id = create_channel(client, enabled=True).json()["channel_id"]
    client.patch("/api/settings/notifications/global", json={"enabled": False})
    items = client.get("/api/settings/notifications").json()["items"]
    assert items[0]["enabled"] is True  # preserved, only the master gate moved


# ══════════════════════════════════════════════════════════════
# Telegram Replace
# ══════════════════════════════════════════════════════════════

def test_replace_preserves_channel_identity(client, db):
    created = create_channel(client, label="Grow Room").json()
    channel_id = created["channel_id"]
    conn = db.get_connection()
    conn.execute(
        "UPDATE notification_channels SET last_sent_at='2026-01-02T03:04:05Z' "
        "WHERE channel_id=?", (channel_id,),
    )
    before = conn.execute(
        "SELECT created_at, secret_id FROM notification_channels WHERE channel_id=?",
        (channel_id,),
    ).fetchone()

    response = client.patch(
        f"/api/settings/notifications/{channel_id}",
        json={"config": {"bot_token": "222222:REPLACEMENT", "chat_id": "-100NEW"}},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["channel_id"] == channel_id
    assert body["label"] == "Grow Room"
    assert body["enabled"] is True
    assert body["configured"] is True
    assert body["last_sent_at"] == "2026-01-02T03:04:05Z"

    after = conn.execute(
        "SELECT created_at, secret_id FROM notification_channels WHERE channel_id=?",
        (channel_id,),
    ).fetchone()
    assert after["created_at"] == before["created_at"]

    blob = conn.execute(
        "SELECT secret_blob FROM hub_secrets WHERE secret_id=?", (after["secret_id"],)
    ).fetchone()["secret_blob"]
    assert json.loads(blob)["bot_token"] == "222222:REPLACEMENT"


def test_replace_preserves_a_disabled_channel_state(client):
    channel_id = create_channel(client, enabled=False).json()["channel_id"]
    body = client.patch(
        f"/api/settings/notifications/{channel_id}",
        json={"config": {"bot_token": "222222:NEW", "chat_id": "-100NEW"}},
    ).json()
    assert body["enabled"] is False


def test_replace_can_accompany_a_label_change(client):
    channel_id = create_channel(client).json()["channel_id"]
    body = client.patch(
        f"/api/settings/notifications/{channel_id}",
        json={
            "label": "Greenhouse",
            "config": {"bot_token": "222222:NEW", "chat_id": "-100NEW"},
        },
    ).json()
    assert body["label"] == "Greenhouse"
    assert body["configured"] is True


def test_replace_requires_the_complete_credential_object(client, db):
    """Secrets are write-only, so a partial replacement has nothing to merge with."""
    channel_id = create_channel(client).json()["channel_id"]
    for partial in (
        {"bot_token": "222222:NEW"},
        {"chat_id": "-100NEW"},
        {},
        {"bot_token": "222222:NEW", "chat_id": ""},
        {"bot_token": "  ", "chat_id": "-100NEW"},
    ):
        response = client.patch(
            f"/api/settings/notifications/{channel_id}", json={"config": partial}
        )
        assert response.status_code == 422, partial

    # Every rejection left the original credential serving.
    blob = db.get_connection().execute(
        "SELECT secret_blob FROM hub_secrets WHERE secret_type='notification_token'"
    ).fetchone()["secret_blob"]
    assert json.loads(blob)["bot_token"] == SENTINEL_TOKEN


def test_replace_leaves_exactly_one_active_secret(client, db):
    channel_id = create_channel(client).json()["channel_id"]
    for i in range(3):
        assert client.patch(
            f"/api/settings/notifications/{channel_id}",
            json={"config": {"bot_token": f"33333{i}:NEW", "chat_id": "-100NEW"}},
        ).status_code == 200

    rows = db.get_connection().execute(
        "SELECT secret_id, status FROM hub_secrets WHERE secret_type='notification_token'"
    ).fetchall()
    assert len(rows) == 1, "no orphan or ambiguous second active secret"
    assert rows[0]["status"] == "active"


def test_replace_relinks_a_detached_secret(client, db):
    """ON DELETE SET NULL can strand a channel; Replace must be able to heal it."""
    channel_id = create_channel(client).json()["channel_id"]
    conn = db.get_connection()
    conn.execute("DELETE FROM hub_secrets WHERE secret_type='notification_token'")
    assert conn.execute(
        "SELECT secret_id FROM notification_channels WHERE channel_id=?", (channel_id,)
    ).fetchone()["secret_id"] is None
    assert client.get(
        "/api/settings/notifications"
    ).json()["items"][0]["configured"] is False

    body = client.patch(
        f"/api/settings/notifications/{channel_id}",
        json={"config": {"bot_token": "444444:RELINK", "chat_id": "-100NEW"}},
    ).json()
    assert body["configured"] is True
    assert conn.execute(
        "SELECT secret_id FROM notification_channels WHERE channel_id=?", (channel_id,)
    ).fetchone()["secret_id"] is not None


def test_replace_does_not_delete_and_recreate_the_channel(client, db):
    """The whole point: keep the channel, change the credential."""
    channel_id = create_channel(client).json()["channel_id"]
    client.patch(
        f"/api/settings/notifications/{channel_id}",
        json={"config": {"bot_token": "222222:NEW", "chat_id": "-100NEW"}},
    )
    items = client.get("/api/settings/notifications").json()["items"]
    assert len(items) == 1
    assert items[0]["channel_id"] == channel_id


# ══════════════════════════════════════════════════════════════
# Secret leakage
# ══════════════════════════════════════════════════════════════

def test_create_response_never_echoes_the_secret(client):
    body = create_channel(client).text
    assert SENTINEL_TOKEN not in body
    assert SENTINEL_CHAT not in body


def test_get_never_exposes_the_secret(client):
    create_channel(client)
    for path in ("/api/settings/notifications", "/api/settings"):
        body = client.get(path).text
        assert SENTINEL_TOKEN not in body
        assert SENTINEL_CHAT not in body


def test_replace_response_never_echoes_either_secret(client):
    channel_id = create_channel(client).json()["channel_id"]
    body = client.patch(
        f"/api/settings/notifications/{channel_id}",
        json={"config": {"bot_token": "555555:SECOND-SENTINEL", "chat_id": "-100SECOND"}},
    ).text
    assert SENTINEL_TOKEN not in body
    assert "555555:SECOND-SENTINEL" not in body


def test_test_failure_response_and_logs_never_echo_the_secret(client, caplog, monkeypatch):
    """urllib quotes the request URL back on several failures — and the token is in it."""
    channel_id = create_channel(client).json()["channel_id"]

    def exploding_urlopen(request, *args, **kwargs):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        raise ValueError(f"unknown url type: {url}")

    monkeypatch.setattr(urllib.request, "urlopen", exploding_urlopen)

    with caplog.at_level(logging.DEBUG):
        response = client.post(f"/api/settings/notifications/{channel_id}/test")

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is False
    assert SENTINEL_TOKEN not in response.text
    assert SENTINEL_CHAT not in response.text
    assert body["message"] == "Send failed"

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert SENTINEL_TOKEN not in logged
    assert SENTINEL_CHAT not in logged


def test_failed_test_does_not_update_last_sent_at(client, monkeypatch):
    channel_id = create_channel(client).json()["channel_id"]

    def failing(*args, **kwargs):
        raise OSError("network down")

    monkeypatch.setattr(urllib.request, "urlopen", failing)
    client.post(f"/api/settings/notifications/{channel_id}/test")
    assert client.get(
        "/api/settings/notifications"
    ).json()["items"][0]["last_sent_at"] is None


def test_unconfigured_channel_test_reports_not_configured(client, db):
    channel_id = create_channel(client).json()["channel_id"]
    db.get_connection().execute(
        "UPDATE hub_secrets SET secret_blob=? WHERE secret_type='notification_token'",
        (json.dumps({"bot_token": "", "chat_id": ""}),),
    )
    body = client.post(f"/api/settings/notifications/{channel_id}/test").json()
    assert body["success"] is False and body["message"] == "Not configured"
    assert body["channel_id"] == channel_id
    assert body["test_id"] == client.get("/api/settings/notifications").json()["items"][0]["last_test_id"]


@pytest.mark.parametrize("invalid", ["revoked", "empty", "whitespace", "missing", "malformed", "wrong_type"])
def test_unconfigured_telegram_channel_cannot_send(client, db, monkeypatch, invalid):
    from nodegarden.alerts.notifier import NotificationDispatcher

    channel_id = create_channel(client).json()["channel_id"]
    conn = db.get_connection()
    where = " WHERE secret_id = (SELECT secret_id FROM notification_channels WHERE channel_id=?)"
    if invalid == "revoked":
        conn.execute("UPDATE hub_secrets SET status='revoked'" + where, (channel_id,))
    elif invalid == "missing":
        conn.execute("UPDATE notification_channels SET secret_id=NULL WHERE channel_id=?", (channel_id,))
    else:
        blob = {
            "empty": '{"bot_token":"test","chat_id":""}',
            "whitespace": '{"bot_token":"test","chat_id":" "}',
            "malformed": "{",
            "wrong_type": '{"bot_token":1,"chat_id":"test"}',
        }[invalid]
        conn.execute("UPDATE hub_secrets SET secret_blob=?" + where, (blob, channel_id))

    def forbidden(*args, **kwargs):
        pytest.fail("Unconfigured channel reached the test transport")

    monkeypatch.setattr(urllib.request, "urlopen", forbidden)
    url = "/api/settings/notifications"
    assert client.get(url).json()["items"][0]["configured"] is False
    assert client.post(f"{url}/{channel_id}/test").json()["success"] is False
    dispatcher = NotificationDispatcher(db, sender=forbidden)
    dispatcher._dispatch("triggered", {"notify": True, "title": "Probe"})
    assert client.get(url).json()["items"][0]["last_sent_at"] is None


def test_test_unknown_channel_is_404(client):
    assert client.post("/api/settings/notifications/nc_nope/test").status_code == 404


# ══════════════════════════════════════════════════════════════
# The test gate is deliberately not the delivery gate
# ══════════════════════════════════════════════════════════════

def test_send_test_bypasses_both_automatic_delivery_gates(client, db, monkeypatch):
    """Explicit user verification, not automatic delivery. Muting must not block it."""
    channel_id = create_channel(client, enabled=False).json()["channel_id"]
    client.patch("/api/settings/notifications/global", json={"enabled": False})

    sent = []

    class FakeResponse:
        def read(self): return b"{}"
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def capture(request, *args, **kwargs):
        sent.append(request)
        return FakeResponse()

    monkeypatch.setattr(urllib.request, "urlopen", capture)
    body = client.post(f"/api/settings/notifications/{channel_id}/test").json()

    assert body["success"] is True
    assert len(sent) == 1
    # ...and the gates are unchanged: a successful test claims nothing about them.
    listing = client.get("/api/settings/notifications").json()
    assert listing["global_notifications_enabled"] is False
    assert listing["items"][0]["enabled"] is False
    assert listing["items"][0]["last_sent_at"] is not None


def test_automatic_delivery_still_honours_every_gate(db, monkeypatch):
    """Settings must not have loosened the dispatcher's gate model."""
    from nodegarden.alerts.notifier import NotificationDispatcher

    now = iso(NOW)
    conn = db.get_connection()
    conn.execute(
        """INSERT INTO hub_secrets (secret_id, secret_type, secret_key, secret_blob,
           status, created_at, updated_at)
           VALUES ('sec_1','notification_token','notification:nc_1:credentials',?,
                   'active',?,?)""",
        (json.dumps({"bot_token": SENTINEL_TOKEN, "chat_id": SENTINEL_CHAT}), now, now),
    )
    conn.execute(
        """INSERT INTO notification_channels (channel_id, channel_type, label,
           secret_id, enabled, created_at, updated_at)
           VALUES ('nc_1','telegram','Ch','sec_1',1,?,?)""",
        (now, now),
    )

    sent = []
    dispatcher = NotificationDispatcher(
        db, sender=lambda token, chat, text: sent.append(text)
    )

    payload = {"node_id": None, "notify": True, "severity": "warning", "title": "T"}
    dispatcher._dispatch("triggered", dict(payload))
    assert len(sent) == 1, "all gates open → delivered"

    conn.execute(
        "UPDATE hub_settings SET value_json='false' "
        "WHERE setting_key='global_notifications_enabled'"
    )
    dispatcher._dispatch("triggered", dict(payload))
    assert len(sent) == 1, "global gate closed → not delivered"

    conn.execute(
        "UPDATE hub_settings SET value_json='true' "
        "WHERE setting_key='global_notifications_enabled'"
    )
    dispatcher._dispatch("triggered", {**payload, "notify": False})
    assert len(sent) == 1, "rule notify=false → not delivered"

    conn.execute("UPDATE notification_channels SET enabled=0")
    dispatcher._dispatch("triggered", dict(payload))
    assert len(sent) == 1, "channel disabled → not delivered"


# ══════════════════════════════════════════════════════════════
# Camera media storage aggregate
# ══════════════════════════════════════════════════════════════

def test_media_storage_with_no_media_is_all_zero(client):
    body = client.get("/api/settings/media-storage").json()
    assert body["snapshot_count"] == 0
    assert body["snapshot_storage_bytes"] == 0
    assert body["timelapse_count"] == 0
    assert body["timelapse_storage_bytes"] == 0
    assert body["total_media_bytes"] == 0
    assert body["calculated_at"].endswith("Z")


def test_media_storage_never_pretends_to_know_the_disk(client):
    """No free space, no capacity, no days-to-full — the hub does not measure them."""
    body = client.get("/api/settings/media-storage").json()
    forbidden = {
        "disk_free_bytes", "disk_total_bytes", "disk_used_percent",
        "days_to_full", "disk_pressure_level", "free_bytes", "capacity_bytes",
    }
    assert not forbidden & set(body)
    assert set(body) == {
        "snapshot_count", "snapshot_storage_bytes",
        "timelapse_count", "timelapse_storage_bytes",
        "total_media_bytes", "calculated_at",
    }


def test_media_storage_counts_one_snapshot_and_one_timelapse(client, db):
    insert_node(db, "cam1")
    insert_snapshot(db, "s1", "cam1", size=1234)
    insert_timelapse(db, "t1", "cam1", size=5678)

    body = client.get("/api/settings/media-storage").json()
    assert body["snapshot_count"] == 1
    assert body["snapshot_storage_bytes"] == 1234
    assert body["timelapse_count"] == 1
    assert body["timelapse_storage_bytes"] == 5678
    assert body["total_media_bytes"] == 1234 + 5678


def test_media_storage_is_hub_wide_across_nodes(client, db):
    insert_node(db, "cam1")
    insert_node(db, "cam2")
    insert_snapshot(db, "s1", "cam1", size=100)
    insert_snapshot(db, "s2", "cam2", size=200)
    insert_timelapse(db, "t1", "cam1", size=1000)
    insert_timelapse(db, "t2", "cam2", size=2000)

    body = client.get("/api/settings/media-storage").json()
    assert body["snapshot_count"] == 2
    assert body["snapshot_storage_bytes"] == 300
    assert body["timelapse_count"] == 2
    assert body["timelapse_storage_bytes"] == 3000
    assert body["total_media_bytes"] == 3300


def test_media_storage_includes_retained_older_generations(client, db):
    """Media from a previous registration still occupies NodeGarden storage."""
    insert_node(db, "cam1", generation="gen_2")
    insert_snapshot(db, "s_old", "cam1", size=100, generation="gen_1")
    insert_snapshot(db, "s_new", "cam1", size=200, generation="gen_2")
    insert_timelapse(db, "t_old", "cam1", size=1000, generation="gen_1")
    insert_timelapse(db, "t_new", "cam1", size=2000, generation="gen_2")

    body = client.get("/api/settings/media-storage").json()
    assert body["snapshot_count"] == 2
    assert body["snapshot_storage_bytes"] == 300
    assert body["timelapse_count"] == 2
    assert body["total_media_bytes"] == 3300


def test_media_storage_excludes_everything_that_owns_no_bytes(client, db):
    """fetch_failed, pruned, pending, failed and in-flight renders are not storage."""
    insert_node(db, "cam1")
    insert_snapshot(db, "s_ok", "cam1", size=100)
    insert_snapshot(db, "s_failed", "cam1", status="fetch_failed")
    insert_snapshot(db, "s_pruned", "cam1", status="pruned")
    insert_snapshot(db, "s_pending", "cam1", status="pending_fetch")
    insert_timelapse(db, "t_ok", "cam1", size=1000)
    insert_timelapse(db, "t_failed", "cam1", status="failed")
    # One active render per node is schema-enforced, so these need their own nodes.
    insert_node(db, "cam2")
    insert_timelapse(db, "t_rendering", "cam2", status="rendering")
    insert_node(db, "cam3")
    insert_timelapse(db, "t_pending", "cam3", status="pending")

    body = client.get("/api/settings/media-storage").json()
    assert body["snapshot_count"] == 1
    assert body["snapshot_storage_bytes"] == 100
    assert body["timelapse_count"] == 1
    assert body["timelapse_storage_bytes"] == 1000
    assert body["total_media_bytes"] == 1100


def test_media_storage_drops_pruned_media_after_a_prune(client, db, media_root):
    """The aggregate tracks the pruner: deleted media stops being counted."""
    insert_node(db, "cam1")
    _stored_snapshot_file(db, media_root, "s_old", "cam1", age_days=200)
    insert_snapshot(db, "s_new", "cam1", size=500)
    before = client.get("/api/settings/media-storage").json()
    assert before["snapshot_count"] == 2

    client.patch(
        "/api/settings/snapshot_retention_days", json={"value": 30, "expected_value": 90}
    )
    RetentionPruner(db).prune_once()

    after = client.get("/api/settings/media-storage").json()
    assert after["snapshot_count"] == 1
    assert after["snapshot_storage_bytes"] == 500
    assert after["total_media_bytes"] == 500


def test_media_storage_total_always_equals_its_parts(client, db):
    insert_node(db, "cam1")
    for i in range(5):
        insert_snapshot(db, f"s{i}", "cam1", size=(i + 1) * 111)
    for i in range(3):
        insert_timelapse(db, f"t{i}", "cam1", size=(i + 1) * 7777)

    body = client.get("/api/settings/media-storage").json()
    assert body["snapshot_storage_bytes"] == sum((i + 1) * 111 for i in range(5))
    assert body["timelapse_storage_bytes"] == sum((i + 1) * 7777 for i in range(3))
    assert body["total_media_bytes"] == (
        body["snapshot_storage_bytes"] + body["timelapse_storage_bytes"]
    )


def test_media_storage_route_is_not_captured_by_the_setting_key_path(client):
    """The static route must win over /{setting_key}, which would 404 it."""
    response = client.get("/api/settings/media-storage")
    assert response.status_code == 200
    assert "snapshot_count" in response.json()


# ══════════════════════════════════════════════════════════════
# Broker: status stays, rotation stays backend-only
# ══════════════════════════════════════════════════════════════

def test_broker_status_is_readable_and_leaks_no_password(client, db):
    now = iso(NOW)
    db.get_connection().execute(
        """INSERT INTO broker_credentials (broker_credential_id, role, username,
           password_hash, status, created_at, updated_at)
           VALUES ('c1','node_shared','nodegarden_nodes','$7$HASHVALUE','active',?,?)""",
        (now, now),
    )
    response = client.get("/api/settings/broker")
    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item == {
        "role": "node_shared",
        "username": "nodegarden_nodes",
        "status": "active",
        "created_at": now,
    }
    assert "HASHVALUE" not in response.text


def test_broker_rotation_endpoint_still_exists(client):
    """Alpha hides rotation in the UI; the operator capability must not be removed."""
    from nodegarden.settings.api import rotate_broker_credential  # noqa: F401

    routes = {getattr(r, "path", None) for r in settings_router.routes}
    assert "/api/settings/broker/rotate" in routes
    # No active credential seeded → 404, which proves the route is reachable.
    assert client.post(
        "/api/settings/broker/rotate", json={"role": "node_shared"}
    ).status_code == 404


def test_notification_validation_does_not_echo_inputs(client):
    path = "/api/settings/notifications"
    config = {"bot_token": SENTINEL_TOKEN, "chat_id": SENTINEL_CHAT}
    channel_id = create_channel(client).json()["channel_id"]
    for response in (
        client.post(path, json={"channel_type": "telegram", "config": config}),
        client.post(path, json={"channel_type": "telegram", "label": "X", "config": {SENTINEL_TOKEN: 1}}),
        client.patch(f"{path}/{channel_id}", json={"config": [config]}),
    ):
        assert response.status_code == 422
        assert SENTINEL_TOKEN not in response.text and SENTINEL_CHAT not in response.text


def test_notification_transport_details_stay_private(client, db, caplog, monkeypatch):
    from nodegarden.alerts.notifier import NotificationDispatcher

    channel_id = create_channel(client).json()["channel_id"]

    def fail(*args, **kwargs):
        raise OSError("private transport detail")

    monkeypatch.setattr(urllib.request, "urlopen", fail)
    response = client.post(f"/api/settings/notifications/{channel_id}/test")
    assert response.status_code == 200 and response.json()["success"] is False
    worker = NotificationDispatcher(db, sender=fail)
    worker._dispatch("triggered", {"notify": True, "title": "Probe"})
    assert "Notification delivery failed" in caplog.text
    assert "private transport detail" not in response.text + caplog.text
    assert client.get("/api/settings/notifications").json()["items"][0]["last_sent_at"] is None

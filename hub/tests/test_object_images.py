"""Illustration storage through the real garden router and disposable SQLite."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import get_args

import pytest
from fastapi import FastAPI

from nodegarden.api.gardens import GardenImage, SystemImage, router
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init import migrate
from test_garden_detail_pass_a import RecordingWebSockets, add_garden, add_system
from test_journal_api import ASGITestClient


GARDEN = "/api/gardens/g_a"
SYSTEM = GARDEN + "/systems/s_a"


def test_allowed_choices_match_both_frontend_sizes():
    base = Path(__file__).resolve().parents[2] / "frontend/public/illustrations"
    for scope, allowed, count in [("garden", GardenImage, 9), ("system", SystemImage, 46)]:
        ids = set(get_args(allowed))
        assert len(ids) == count
        for size in ("192", "768"):
            assert {p.stem for p in (base / size).glob(f"{scope}.*.webp")} == ids


def test_existing_database_and_ownership(tmp_path, monkeypatch):
    path = str(tmp_path / "upgrade.db")
    previous = [(v, p) for v, p in migrate._discover_migrations() if v <= 20]
    with monkeypatch.context() as patch:
        patch.setattr(migrate, "_discover_migrations", lambda: previous)
        migrate.run_migrations(path)
    db = SQLiteManager(path)
    add_garden(db, "g_a")
    add_system(db, "s_a", "g_a")
    conn = db.get_connection()

    def snapshot():
        return [tuple(conn.execute(f"SELECT * FROM {table}").fetchone())
                for table in ("gardens", "systems")]

    before = snapshot()
    migrate.run_migrations(path)
    assert snapshot() == before
    assert list(conn.execute("SELECT * FROM object_images")) == []
    for keys in [(None, None), ("g_a", "s_a"), ("g_missing", None), (None, "s_missing")]:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO object_images VALUES (?, ?, 'image')", keys)
    conn.execute("INSERT INTO object_images VALUES ('g_a', NULL, 'garden.default')")
    conn.execute("INSERT INTO object_images VALUES (NULL, 's_a', 'system.default')")
    for keys in [("g_a", None), (None, "s_a")]:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO object_images VALUES (?, ?, 'image')", keys)
    migrate.run_migrations(path)
    assert conn.execute("SELECT count(*) FROM object_images").fetchone()[0] == 2
    conn.execute("DELETE FROM gardens")
    assert list(conn.execute("SELECT * FROM object_images")) == []
    assert list(conn.execute("PRAGMA foreign_key_check")) == []
    db.close()


@pytest.fixture
def api(tmp_path):
    path = str(tmp_path / "garden.db")
    migrate.run_migrations(path)
    app = FastAPI()
    app.include_router(router)
    db = app.state.db = SQLiteManager(path)
    events = app.state.ws_manager = RecordingWebSockets()
    add_garden(db, "g_a")
    add_system(db, "s_a", "g_a")
    with ASGITestClient(app) as client:
        yield client, db.get_connection(), events.calls
    db.close()


def test_all_selectable_ids_round_trip(api):
    client, _, _ = api
    for path, model in [(GARDEN, GardenImage), (SYSTEM, SystemImage)]:
        for image in get_args(model):
            assert client.patch(path, json={"image_id": image}).json()["image_id"] == image
            detail = client.get(GARDEN).json()
            item = detail if path == GARDEN else detail["systems"][0]
            assert item["image_id"] == image


def test_create_defaults_explicit_choices_noop_and_clear(api):
    client, conn, events = api
    garden = client.post("/api/gardens", json={"name": "B"}).json()
    new = f"/api/gardens/{garden['garden_id']}"
    system = client.post(new + "/systems", json={"name": "B"}).json()
    assert garden["image_id"] is system["image_id"] is None
    events.clear()
    for path, image in [(GARDEN, "garden.default"), (SYSTEM, "system.default")]:
        assert client.get(GARDEN).status_code == 200
        for _ in range(2):
            assert client.patch(path, json={"image_id": image}).json()["image_id"] == image
    assert events == [
        ("gardens", "garden_updated", {"garden_id": "g_a", "updated_fields": ["image_id"]}),
        ("gardens", "system_updated", {
            "garden_id": "g_a", "system_id": "s_a", "updated_fields": ["image_id"],
        }),
    ]
    item = client.get(GARDEN).json()
    assert item["image_id"] == "garden.default"
    assert item["systems"][0]["image_id"] == "system.default"
    assert client.get(new).json()["systems"][0]["image_id"] is None
    assert client.patch(GARDEN, json={"image_id": None}).json()["image_id"] is None
    assert client.delete(SYSTEM).status_code == 204
    assert list(conn.execute("SELECT * FROM object_images")) == []


def test_unknown_existing_ids_survive_metadata_changes_and_rejected_patches(api):
    client, conn, events = api
    conn.execute("INSERT INTO object_images VALUES ('g_a', NULL, 'garden.future')")
    conn.execute("INSERT INTO object_images VALUES (NULL, 's_a', 'system.future')")
    assert client.patch(GARDEN, json={"description": "North"}).json()["image_id"] == "garden.future"
    assert client.patch(SYSTEM, json={"name": "New"}).json()["image_id"] == "system.future"
    assert client.post(GARDEN + "/systems", json={"name": "Taken"}).status_code == 201
    events.clear()
    before = client.get(GARDEN).json()
    assert client.patch(SYSTEM, json={"name": "Taken", "image_id": "system.default"}).status_code == 409
    for name in (None, "", "x" * 101):
        assert client.patch(SYSTEM, json={"name": name, "image_id": "system.default"}).status_code == 422
    for path, wrong in [(GARDEN, "system.default"), (SYSTEM, "garden.home")]:
        assert client.patch(path, json={}).status_code == 422
        for invalid in (wrong, "board.default", "garden.future", "system.future", "system.pot.radish",
                        "../garden.home", "https://example.org", "", 12, {}):
            assert client.patch(path, json={"name": "Lost", "image_id": invalid}).status_code == 422
    assert events == []
    foreign = client.post("/api/gardens", json={"name": "Elsewhere"}).json()
    other = f"/api/gardens/{foreign['garden_id']}/systems/s_a"
    assert client.patch(other, json={"image_id": "system.default"}).status_code == 404
    assert client.get(GARDEN).json() == before
    assert [name for _, name, _ in events] == ["garden_created"]
    assert client.patch(SYSTEM, json={"image_id": "system.default"}).json()["name"] == "New"


def test_second_client_and_parallel_rename(api, tmp_path):
    client, _, _ = api
    app = FastAPI()
    app.include_router(router)
    app.state.db = SQLiteManager(str(tmp_path / "garden.db"))
    neutral = "system.dutch-buckets.neutral"
    pepper = "system.dutch-buckets.bell-pepper"
    with ASGITestClient(app) as other:
        assert client.get(GARDEN).json()["systems"][0]["image_id"] is None
        assert client.patch(SYSTEM, json={"image_id": neutral}).json()["image_id"] == neutral
        assert other.get(GARDEN).json()["systems"][0]["image_id"] == neutral
        with ThreadPoolExecutor(max_workers=2) as pool:
            rename = pool.submit(other.patch, SYSTEM, json={"name": "South"})
            select = pool.submit(client.patch, SYSTEM, json={"image_id": pepper})
            assert rename.result().status_code == select.result().status_code == 200
        assert other.patch(GARDEN, json={"name": "North", "description": "Keep"}).status_code == 200
        assert client.patch(GARDEN, json={"image_id": "garden.home"}).status_code == 200
        for garden in (client.get(GARDEN).json(), other.get("/api/gardens").json()["items"][0]):
            assert (garden["name"], garden["description"], garden["image_id"]) == (
                "North", "Keep", "garden.home")
            system, = garden["systems"]
            assert (system["system_id"], system["name"], system["image_id"]) == ("s_a", "South", pepper)
    app.state.db.close()

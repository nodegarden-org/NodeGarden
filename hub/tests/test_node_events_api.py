"""Node event feed: filtering, ordering, cursor pagination, generation scope.

This is the node's diagnostic history surface. Events are append-only and
scoped to a registration generation, so a re-registered node must not inherit
the previous device's history.

Ported from the pre-pytest standalone script for the post-test-report fixes,
against the current response shape.
"""

import json

import pytest
from fastapi import FastAPI

from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.onboarding.api import router as onboarding_router
from test_journal_api import ASGITestClient


CREATED = "2026-07-04T12:00:00Z"
GENERATION = "gen_1"

# occurred_at ascending; the endpoint must return them newest first.
EVENTS = [
    ("evt_a", "sensor", "warning", "read_failed",
     "Sensor read failed: ph_1", None, "2026-07-04T12:00:00Z"),
    ("evt_b", "sensor", "warning", "read_failed",
     "Sensor read failed: soil_1", None, "2026-07-04T12:01:00Z"),
    ("evt_c", "lifecycle", "info", "provisioned",
     "Node provisioned", '{"garden_id": "g1"}', "2026-07-04T12:02:00Z"),
]


def make_db(tmp_path):
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    db = SQLiteManager(path)
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (CREATED, CREATED),
    )
    conn.execute(
        """INSERT INTO nodes (node_id, name, garden_id, board_profile_id,
           provisioning_state, has_camera, psram_size, registration_generation,
           discovered_at, created_at, updated_at)
           VALUES ('n1', 'Node', 'g1', 'bp_devkit30', 'provisioned', 0, 0, ?,
                   ?, ?, ?)""",
        (GENERATION, CREATED, CREATED, CREATED),
    )
    for event_id, category, severity, code, message, details, at in EVENTS:
        add_event(db, event_id, category, severity, code, message, details, at)
    return db


def add_event(db, event_id, category, severity, code, message, details, at,
              generation=GENERATION):
    db.get_connection().execute(
        """INSERT INTO node_events (event_id, node_id, category, severity,
           event_code, message, details_json, occurred_at, created_at,
           generation_id) VALUES (?, 'n1', ?, ?, ?, ?, ?, ?, ?, ?)""",
        (event_id, category, severity, code, message, details, at, at,
         generation),
    )


@pytest.fixture
def client(tmp_path):
    db = make_db(tmp_path)
    app = FastAPI()
    app.state.db = db
    app.include_router(onboarding_router)
    with ASGITestClient(app) as running:
        running.db = db
        yield running


def test_events_are_returned_newest_first_with_the_documented_fields(client):
    body = client.get("/api/nodes/n1/events").json()

    assert [item["event_id"] for item in body["items"]] == [
        "evt_c", "evt_b", "evt_a"
    ]
    assert set(body["items"][0]) == {
        "node_id", "event_id", "category", "code", "severity",
        "message", "details", "occurred_at", "created_at",
    }
    assert body["items"][0]["code"] == "provisioned"
    assert body["has_more"] is False
    assert body["next_cursor"] is None


def test_details_json_is_returned_as_an_object_not_a_string(client):
    body = client.get("/api/nodes/n1/events?category=lifecycle").json()
    assert body["items"][0]["details"] == {"garden_id": "g1"}


def test_events_without_details_return_null(client):
    body = client.get("/api/nodes/n1/events?category=sensor").json()
    assert all(item["details"] is None for item in body["items"])


def test_category_filter_narrows_the_feed(client):
    body = client.get("/api/nodes/n1/events?category=sensor").json()
    assert len(body["items"]) == 2
    assert {item["category"] for item in body["items"]} == {"sensor"}


def test_severity_filter_narrows_the_feed(client):
    body = client.get("/api/nodes/n1/events?severity=info").json()
    assert [item["event_id"] for item in body["items"]] == ["evt_c"]


def test_since_filter_is_inclusive_of_its_timestamp(client):
    body = client.get(
        "/api/nodes/n1/events?since=2026-07-04T12:01:00Z").json()
    assert [item["event_id"] for item in body["items"]] == ["evt_c", "evt_b"]


def test_cursor_pagination_walks_the_feed_without_gaps_or_repeats(client):
    seen = []
    query = "/api/nodes/n1/events?limit=1"
    for _ in range(len(EVENTS)):
        body = client.get(query).json()
        assert len(body["items"]) == 1
        seen.append(body["items"][0]["event_id"])
        if not body["has_more"]:
            break
        cursor = body["next_cursor"]
        assert set(cursor) == {"before_occurred_at", "before_event_id"}
        query = (
            f"/api/nodes/n1/events?limit=1"
            f"&before_occurred_at={cursor['before_occurred_at']}"
            f"&before_event_id={cursor['before_event_id']}"
        )

    assert seen == ["evt_c", "evt_b", "evt_a"]
    assert client.get(query).json()["has_more"] is False


def test_has_more_is_false_on_the_last_page(client):
    body = client.get("/api/nodes/n1/events?limit=3").json()
    assert body["has_more"] is False
    assert body["next_cursor"] is None


def test_events_from_a_previous_registration_are_not_returned(client):
    # A re-registered node must not inherit the old device's history.
    add_event(client.db, "evt_old", "lifecycle", "info", "provisioned",
              "Previous registration", None, "2026-07-04T13:00:00Z",
              generation="gen_0")

    body = client.get("/api/nodes/n1/events").json()
    assert "evt_old" not in [item["event_id"] for item in body["items"]]
    assert len(body["items"]) == len(EVENTS)


def test_unknown_node_is_not_found(client):
    assert client.get("/api/nodes/nope/events").status_code == 404


def test_removed_node_is_not_found(client):
    client.db.get_connection().execute(
        "UPDATE nodes SET removed_at=? WHERE node_id='n1'", (CREATED,))
    assert client.get("/api/nodes/n1/events").status_code == 404


def test_limit_outside_the_allowed_range_is_rejected(client):
    assert client.get("/api/nodes/n1/events?limit=0").status_code == 422
    assert client.get("/api/nodes/n1/events?limit=201").status_code == 422

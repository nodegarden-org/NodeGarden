"""Journal Slice 7A API checks (standalone, no pytest dependency)."""

import json as jsonlib
import socket
import sqlite3
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request as UrlRequest, urlopen
from zoneinfo import ZoneInfo

from fastapi import FastAPI
import uvicorn

from nodegarden.api.journal import router
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations


class TestResponse:
    def __init__(self, status_code: int, body: bytes):
        self.status_code = status_code
        self._body = body
        self.text = body.decode("utf-8")

    def json(self):
        return jsonlib.loads(self._body) if self._body else None


class ASGITestClient:
    """Dependency-free HTTP client for the real FastAPI ASGI application.

    Starlette's TestClient currently requires the undeclared httpx2 package.
    This driver runs the declared Uvicorn runtime on an ephemeral loopback port,
    exercising routing, Pydantic validation, dependencies, and serialization.
    """

    def __init__(self, app: FastAPI):
        self.app = app

    def __enter__(self):
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.bind(("127.0.0.1", 0))
        self.port = self.socket.getsockname()[1]
        config = uvicorn.Config(
            self.app,
            host="127.0.0.1",
            port=self.port,
            log_level="error",
            lifespan="on",
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(
            target=self.server.run, kwargs={"sockets": [self.socket]}, daemon=True
        )
        self.thread.start()
        deadline = time.monotonic() + 5
        while not self.server.started and self.thread.is_alive():
            if time.monotonic() >= deadline:
                raise RuntimeError("Uvicorn test server did not start")
            time.sleep(0.01)
        return self

    def __exit__(self, *_args):
        self.server.should_exit = True
        self.thread.join(timeout=5)
        self.socket.close()
        return False

    def get(self, path: str):
        return self.request("GET", path)

    def post(self, path: str, *, json=None):
        return self.request("POST", path, json=json)

    def patch(self, path: str, *, json=None):
        return self.request("PATCH", path, json=json)

    def delete(self, path: str):
        return self.request("DELETE", path)

    def request(self, method: str, path: str, *, json=None):
        body = (
            jsonlib.dumps(json, separators=(",", ":")).encode("utf-8")
            if json is not None else None
        )
        headers = {"Content-Type": "application/json"} if json is not None else {}
        request = UrlRequest(
            f"http://127.0.0.1:{self.port}{path}",
            data=body,
            headers=headers,
            method=method,
        )
        try:
            with urlopen(request, timeout=5) as response:
                return TestResponse(response.status, response.read())
        except HTTPError as error:
            return TestResponse(error.code, error.read())


def create_app(db_path: str, tz: str = "Europe/Berlin") -> tuple[FastAPI, SQLiteManager]:
    db = SQLiteManager(db_path)

    @asynccontextmanager
    async def lifespan(current_app: FastAPI):
        current_app.state.db = db
        current_app.state.settings = SimpleNamespace(tz=tz)
        yield

    app = FastAPI(lifespan=lifespan)
    app.include_router(router)
    return app, db


def seed_context(db: SQLiteManager):
    now = "2020-01-01T00:00:00Z"
    with db.transaction() as conn:
        for gid, name in (("g_a", "Garden A"), ("g_b", "Garden B")):
            conn.execute(
                "INSERT INTO gardens VALUES (?, ?, NULL, 0, ?, ?)",
                (gid, name, now, now),
            )
        conn.execute(
            "INSERT INTO systems VALUES ('s_a', 'g_a', 'System A', ?, ?)",
            (now, now),
        )
        conn.execute(
            "INSERT INTO systems VALUES ('s_b', 'g_b', 'System B', ?, ?)",
            (now, now),
        )
        nodes = (
            ("n_full", "Node Full", "g_a", "s_a"),
            ("n_garden", None, "g_a", None),
            ("n_bad", "Node Bad", "g_b", "s_a"),
        )
        for nid, name, gid, sid in nodes:
            conn.execute(
                """
                INSERT INTO nodes (
                    node_id, name, garden_id, system_id, provisioning_state,
                    discovered_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'provisioned', ?, ?, ?)
                """,
                (nid, name, gid, sid, now, now, now),
            )


def payload(key, *, subtype="note", title="Entry", body="Body",
            day="2020-01-02", time=None, scope_type="global", scope_id=None):
    return {
        "client_request_id": key,
        "subtype": subtype,
        "title": title,
        "body": body,
        "effective": {"date": day, "time": time},
        "scope": {"type": scope_type, "id": scope_id},
    }


def assert_error(response, status, code):
    assert response.status_code == status, response.text
    assert response.json()["detail"]["error"] == code, response.json()


def main():
    with tempfile.TemporaryDirectory(prefix="nodegarden-journal-api-") as tmp:
        db_path = str(Path(tmp) / "journal.db")
        run_migrations(db_path)
        app, db = create_app(db_path)
        seed_context(db)

        with ASGITestClient(app) as client:
            # First run is an authoritative fact about the whole Journal,
            # not about the visible month.
            state = client.get("/api/journal/state")
            assert state.status_code == 200, state.text
            assert state.json()["has_any_items"] is False
            assert state.json()["timezone"] == "Europe/Berlin"
            assert state.json()["today"] == (
                datetime.now(ZoneInfo("Europe/Berlin")).date().isoformat()
            )
            assert state.json()["sources"] == {
                "manual": "available", "alerts": "available"
            }

            # Global date-only create.
            r = client.post("/api/journal/entries", json=payload("req_global"))
            assert r.status_code == 201, r.text
            global_item = r.json()
            assert global_item["item_id"].startswith("je_")
            assert len(global_item["item_id"]) == 19
            assert global_item["time"]["precision"] == "date"
            assert global_item["time"]["effective_at"] is None

            # Garden, system (+ garden), full node, and node without system.
            garden = client.post(
                "/api/journal/entries",
                json=payload("req_garden", scope_type="garden", scope_id="g_a"),
            )
            assert garden.status_code == 201
            assert garden.json()["context"]["garden"]["snapshot_name"] == "Garden A"

            system = client.post(
                "/api/journal/entries",
                json=payload("req_system", scope_type="system", scope_id="s_a"),
            )
            assert system.status_code == 201
            assert system.json()["context"]["system"]["snapshot_name"] == "System A"
            assert system.json()["context"]["garden"]["entity_id"] == "g_a"

            node = client.post(
                "/api/journal/entries",
                json=payload("req_node", scope_type="node", scope_id="n_full"),
            )
            assert node.status_code == 201
            assert node.json()["context"]["node"]["snapshot_name"] == "Node Full"
            assert node.json()["context"]["system"]["entity_id"] == "s_a"
            assert node.json()["context"]["garden"]["entity_id"] == "g_a"

            node_garden = client.post(
                "/api/journal/entries",
                json=payload("req_node_g", scope_type="node", scope_id="n_garden"),
            )
            assert node_garden.status_code == 201
            assert node_garden.json()["context"]["node"]["snapshot_name"] is None
            assert node_garden.json()["context"]["system"] is None
            assert node_garden.json()["context"]["garden"]["entity_id"] == "g_a"

            assert_error(
                client.post(
                    "/api/journal/entries",
                    json=payload("req_bad", scope_type="node", scope_id="n_bad"),
                ),
                409, "context_inconsistent",
            )
            missing = client.post(
                "/api/journal/entries",
                json=payload("req_missing", scope_type="garden", scope_id="g_missing"),
            )
            assert missing.status_code == 404

            # Datetime is localized with the configured hub offset.
            timed = client.post(
                "/api/journal/entries",
                json=payload("req_timed", day="2020-07-01", time="14:30"),
            )
            assert timed.status_code == 201, timed.text
            assert timed.json()["time"]["effective_at"] == "2020-07-01T14:30+02:00"
            assert timed.json()["time"]["timezone"] == "Europe/Berlin"

            local_now = datetime.now(ZoneInfo("Europe/Berlin"))
            tomorrow = (local_now.date() + timedelta(days=1)).isoformat()
            assert_error(
                client.post(
                    "/api/journal/entries", json=payload("req_future_d", day=tomorrow)
                ),
                422, "future_journal_entry",
            )
            future_time = local_now + timedelta(minutes=5)
            assert_error(
                client.post(
                    "/api/journal/entries",
                    json=payload(
                        "req_future_t", day=future_time.date().isoformat(),
                        time=future_time.strftime("%H:%M"),
                    ),
                ),
                422, "future_journal_entry",
            )

            # Expectations are the one manual subtype allowed ahead of the
            # hub clock. Every other subtype keeps the future rejection.
            future_expectation = client.post(
                "/api/journal/entries",
                json=payload(
                    "req_exp_future", subtype="expectation",
                    title="Expected germination", day=tomorrow,
                ),
            )
            assert future_expectation.status_code == 201, future_expectation.text
            assert future_expectation.json()["subtype"] == "expectation"
            assert future_expectation.json()["time"]["effective_date"] == tomorrow
            far_future = (local_now.date() + timedelta(days=75)).isoformat()
            timed_expectation = client.post(
                "/api/journal/entries",
                json=payload(
                    "req_exp_timed", subtype="expectation",
                    title="Expected first harvest", day=far_future, time="09:00",
                ),
            )
            assert timed_expectation.status_code == 201, timed_expectation.text
            assert timed_expectation.json()["time"]["precision"] == "datetime"
            past_expectation = client.post(
                "/api/journal/entries",
                json=payload(
                    "req_exp_past", subtype="expectation",
                    title="Expected roots", day="2020-01-02",
                ),
            )
            assert past_expectation.status_code == 201, past_expectation.text
            for subtype in ("observation", "care", "planting", "other"):
                assert_error(
                    client.post(
                        "/api/journal/entries",
                        json=payload(
                            f"req_future_{subtype}", subtype=subtype, day=tomorrow
                        ),
                    ),
                    422, "future_journal_entry",
                )

            # A subtype change alone may not strand a future date on a
            # subtype that is not allowed to hold one.
            expectation_id = future_expectation.json()["item_id"]
            assert_error(
                client.patch(
                    f"/api/journal/entries/{expectation_id}",
                    json={"expected_revision": 1, "subtype": "observation"},
                ),
                422, "future_journal_entry",
            )
            moved_further = client.patch(
                f"/api/journal/entries/{expectation_id}",
                json={
                    "expected_revision": 1,
                    "effective": {"date": far_future, "time": None},
                },
            )
            assert moved_further.status_code == 200, moved_further.text
            assert moved_further.json()["time"]["effective_date"] == far_future
            corrected = client.patch(
                f"/api/journal/entries/{expectation_id}",
                json={
                    "expected_revision": 2,
                    "subtype": "observation",
                    "effective": {"date": "2020-01-02", "time": None},
                },
            )
            assert corrected.status_code == 200, corrected.text
            assert corrected.json()["subtype"] == "observation"
            back_to_expectation = client.patch(
                f"/api/journal/entries/{expectation_id}",
                json={
                    "expected_revision": 3,
                    "subtype": "expectation",
                    "effective": {"date": far_future, "time": None},
                },
            )
            assert back_to_expectation.status_code == 200, back_to_expectation.text
            # A past record may become an expectation without moving its date.
            past_note = client.post(
                "/api/journal/entries",
                json=payload("req_past_note", day="2020-01-02", title="Past note"),
            )
            became_expectation = client.patch(
                f"/api/journal/entries/{past_note.json()['item_id']}",
                json={"expected_revision": 1, "subtype": "expectation"},
            )
            assert became_expectation.status_code == 200, became_expectation.text
            assert became_expectation.json()["subtype"] == "expectation"

            # Idempotency: identical retry returns current original resource.
            idem_payload = payload(
                "req_idem", title="  Trimmed title  ", scope_type="garden", scope_id="g_a"
            )
            first = client.post("/api/journal/entries", json=idem_payload)
            retry = client.post("/api/journal/entries", json=idem_payload)
            assert first.status_code == 201 and retry.status_code == 200
            assert first.json()["item_id"] == retry.json()["item_id"]
            assert retry.json()["title"] == "Trimmed title"
            count = db.get_connection().execute(
                "SELECT COUNT(*) FROM journal_entries WHERE client_request_id='req_idem'"
            ).fetchone()[0]
            assert count == 1
            with db.transaction() as conn:
                conn.execute("UPDATE gardens SET name='Retry Rename' WHERE garden_id='g_a'")
            renamed_retry = client.post("/api/journal/entries", json=idem_payload)
            assert renamed_retry.status_code == 200
            assert renamed_retry.json()["context"]["garden"]["snapshot_name"] == "Garden A"
            changed = dict(idem_payload)
            changed["title"] = "Different"
            assert_error(
                client.post("/api/journal/entries", json=changed),
                409, "idempotency_key_reused",
            )

            # Snapshot survives rename; current name follows inventory.
            with db.transaction() as conn:
                conn.execute("UPDATE gardens SET name='Garden Renamed' WHERE garden_id='g_a'")
            detail = client.get(f"/api/journal/items/{garden.json()['item_id']}").json()
            assert detail["context"]["garden"]["snapshot_name"] == "Garden A"
            assert detail["context"]["garden"]["current_name"] == "Garden Renamed"
            assert detail["body"] == "Body"

            # Inclusive range, AND snapshot filters, ordering and counts.
            client.post(
                "/api/journal/entries",
                json=payload("req_sort_a", day="2020-01-03", title="Date only"),
            )
            client.post(
                "/api/journal/entries",
                json=payload("req_sort_b", day="2020-01-03", time="08:00", title="Timed"),
            )
            with db.transaction() as conn:
                conn.execute(
                    "UPDATE nodes SET garden_id='g_b', system_id='s_b' "
                    "WHERE node_id='n_full'"
                )
            listed = client.get(
                "/api/journal/items?date_from=2020-01-02&date_to=2020-01-03"
            )
            assert listed.status_code == 200
            data = listed.json()
            assert data["counts_by_date"]["2020-01-03"] == 2
            day3 = [x for x in data["items"] if x["time"]["effective_date"] == "2020-01-03"]
            # Canonical order: a day runs on the clock, undated items follow.
            assert [x["title"] for x in day3] == ["Timed", "Date only"]
            filtered = client.get(
                "/api/journal/items?date_from=2020-01-02&date_to=2020-01-02"
                "&garden_id=g_a&system_id=s_a&node_id=n_full"
            ).json()
            assert [x["item_id"] for x in filtered["items"]] == [node.json()["item_id"]]
            assert filtered["counts_by_date"] == {"2020-01-02": 1}
            exactly_93 = client.get(
                "/api/journal/items?date_from=2020-01-01&date_to=2020-04-02"
            )
            assert exactly_93.status_code == 200, exactly_93.text
            assert_error(
                client.get(
                    "/api/journal/items?date_from=2020-01-01&date_to=2020-04-03"
                ),
                422, "invalid_date_range",
            )

            # Patch revision, conflict, then context replacement.
            entry_id = global_item["item_id"]
            patched = client.patch(
                f"/api/journal/entries/{entry_id}",
                json={"expected_revision": 1, "title": "Edited"},
            )
            assert patched.status_code == 200
            assert patched.json()["revision"] == 2
            missing_revision = client.patch(
                f"/api/journal/entries/{entry_id}", json={"title": "No revision"}
            )
            assert missing_revision.status_code == 422
            stale = client.patch(
                f"/api/journal/entries/{entry_id}",
                json={"expected_revision": 1, "title": "Stale"},
            )
            assert_error(stale, 409, "edit_conflict")
            assert stale.json()["detail"]["current_revision"] == 2
            moved = client.patch(
                f"/api/journal/entries/{entry_id}",
                json={
                    "expected_revision": 2,
                    "scope": {"type": "system", "id": "s_b"},
                },
            )
            assert moved.status_code == 200
            assert moved.json()["revision"] == 3
            assert moved.json()["context"]["system"]["entity_id"] == "s_b"
            assert moved.json()["context"]["garden"]["entity_id"] == "g_b"

            # Physical inventory deletes do not delete entries.
            deleted_garden_id = garden.json()["item_id"]
            deleted_system_id = system.json()["item_id"]
            deleted_node_id = node.json()["item_id"]
            with db.transaction() as conn:
                conn.execute("DELETE FROM nodes WHERE node_id='n_full'")
                conn.execute("DELETE FROM systems WHERE system_id='s_a'")
                conn.execute("DELETE FROM nodes WHERE node_id='n_garden'")
                conn.execute("DELETE FROM nodes WHERE node_id='n_bad'")
                conn.execute("DELETE FROM gardens WHERE garden_id='g_a'")
            for item_id in (deleted_garden_id, deleted_system_id, deleted_node_id):
                assert client.get(f"/api/journal/items/{item_id}").status_code == 200
            deleted_context = client.get(
                f"/api/journal/items/{deleted_system_id}"
            ).json()["context"]
            assert deleted_context["system"]["availability"] == "deleted"
            assert deleted_context["system"]["current_name"] is None
            assert deleted_context["garden"]["availability"] == "deleted"

            options = client.get(
                "/api/journal/filter-options?date_from=2020-01-02&date_to=2020-01-02"
            )
            assert options.status_code == 200
            option_data = options.json()
            assert any(x["entity_id"] == "s_a" and x["availability"] == "deleted"
                       for x in option_data["systems"])
            assert any(x["entity_id"] == "g_a" and x["snapshot_name"] == "Garden A"
                       for x in option_data["gardens"])
            # Expectation is an ordinary manual subtype in the filters.
            assert "expectation" in option_data["subtypes"]

            # Delete is physical and repeat is 404.
            inventory_before = tuple(
                db.get_connection().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("gardens", "systems", "nodes")
            )
            assert client.delete(f"/api/journal/entries/{entry_id}").status_code == 204
            assert client.delete(f"/api/journal/entries/{entry_id}").status_code == 404
            inventory_after = tuple(
                db.get_connection().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("gardens", "systems", "nodes")
            )
            assert inventory_after == inventory_before

            # History that sits far outside any visible month still means the
            # Journal is not on its first run.
            assert client.get("/api/journal/state").json()["has_any_items"] is True

        db.close()

    alert_only_first_run()
    hub_timezone_owns_today()

    print("Journal API tests: PASS")


def alert_only_first_run():
    """An Alert Episode is Journal history even with zero manual entries."""
    with tempfile.TemporaryDirectory(prefix="nodegarden-journal-first-run-") as tmp:
        db_path = str(Path(tmp) / "journal.db")
        run_migrations(db_path)
        app, db = create_app(db_path)
        seed_context(db)

        with ASGITestClient(app) as client:
            assert client.get("/api/journal/state").json()["has_any_items"] is False
            with db.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO alert_events (
                        alert_event_id, alert_rule_id, node_id, measurement_id,
                        alert_type, severity, title, lifecycle_status,
                        triggered_at, last_triggered_at, created_at
                    ) VALUES (
                        'ae_only', NULL, 'n_full', 'ec_1', 'threshold_breach',
                        'warning', 'EC above target', 'open',
                        '2020-01-02T08:00:00Z', '2020-01-02T08:00:00Z',
                        '2020-01-02T08:00:00Z'
                    )
                    """
                )
            state = client.get("/api/journal/state").json()
            assert state["has_any_items"] is True
            assert client.get(
                "/api/journal/items?date_from=2020-01-02&date_to=2020-01-02"
            ).json()["items"][0]["item_type"] == "alert"

            # An unreadable Alert source must not be reported as "no history".
            with db.transaction() as conn:
                conn.execute("DROP TABLE alert_events")
            degraded = client.get("/api/journal/state").json()
            assert degraded["sources"]["alerts"] == "unavailable"
            assert degraded["has_any_items"] is False

        db.close()


def hub_timezone_owns_today():
    """Today and future validation follow the hub, never the requester."""
    hub_tz = "Pacific/Kiritimati"  # UTC+14, ahead of every developer machine
    with tempfile.TemporaryDirectory(prefix="nodegarden-journal-tz-") as tmp:
        db_path = str(Path(tmp) / "journal.db")
        run_migrations(db_path)
        app, db = create_app(db_path, tz=hub_tz)

        with ASGITestClient(app) as client:
            hub_now = datetime.now(ZoneInfo(hub_tz))
            state = client.get("/api/journal/state").json()
            assert state["timezone"] == hub_tz
            assert state["today"] == hub_now.date().isoformat()

            # The hub's today is frequently the machine's tomorrow. It is
            # still a valid past/present date for a normal entry.
            today_at_hub = client.post(
                "/api/journal/entries",
                json=payload(
                    "req_tz_today", day=hub_now.date().isoformat(), title="Hub today"
                ),
            )
            assert today_at_hub.status_code == 201, today_at_hub.text
            assert today_at_hub.json()["time"]["timezone"] == hub_tz

            # The day after the hub's today is future for every subtype but
            # the expectation.
            hub_tomorrow = (hub_now.date() + timedelta(days=1)).isoformat()
            assert_error(
                client.post(
                    "/api/journal/entries",
                    json=payload("req_tz_future", day=hub_tomorrow),
                ),
                422, "future_journal_entry",
            )
            expectation = client.post(
                "/api/journal/entries",
                json=payload(
                    "req_tz_expect", subtype="expectation", day=hub_tomorrow,
                    time="23:30", title="Expected first flowers",
                ),
            )
            assert expectation.status_code == 201, expectation.text
            assert expectation.json()["time"]["effective_at"].startswith(hub_tomorrow)
            assert_error(
                client.patch(
                    f"/api/journal/entries/{expectation.json()['item_id']}",
                    json={"expected_revision": 1, "subtype": "note"},
                ),
                422, "future_journal_entry",
            )

        db.close()


if __name__ == "__main__":
    main()

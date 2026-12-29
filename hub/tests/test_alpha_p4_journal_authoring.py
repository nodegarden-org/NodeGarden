"""P4.4b • bind reference requests and recovery to the real Journal API."""
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException, Response

from nodegarden.api import journal
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from test_alpha_p4_journal import Clock, FILE, project

WIRE = FILE.with_name("journal-authoring.json")


def exercise(db):
    settings = SimpleNamespace(tz="Europe/Berlin")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=settings)))

    def create(payload, status=201):
        response = Response(status_code=201)
        item = journal.create_entry(journal.CreateEntryRequest(**payload), request, response, db)
        assert response.status_code == status
        return item

    def edit(item, **changes):
        body = journal.PatchEntryRequest(expected_revision=item["revision"], **changes)
        result = journal.patch_entry(item["item_id"], body, request, db)
        assert result == journal.get_item(item["item_id"], db)
        return result

    project(db)
    payload = dict(client_request_id="winter", subtype="note", title="Winter water check",
                   effective=dict(date="2026-12-16", time="09:10"), body=None,
                   scope=dict(type="system", id="strawberry-tower"))
    before = create(payload)
    assert create(payload, 200) == before
    with pytest.raises(HTTPException) as err:
        create(dict(payload, title="Other"))
    assert err.value.status_code == 409 and err.value.detail["error"] == "idempotency_key_reused"
    moment = datetime.fromisoformat(before["time"]["effective_at"])
    assert moment.astimezone(timezone.utc).isoformat() == "2026-12-16T08:10:00+00:00"
    date_only = create(dict(payload, client_request_id="date", effective=dict(date="2026-12-16")))
    dst = {}
    for day, offset in [("03-28", "+01:00"), ("03-29", "+02:00"),
                        ("10-24", "+02:00"), ("10-25", "+01:00")]:
        sample = create(dict(payload, client_request_id=day,
                             effective=dict(date="2026-" + day, time="09:10")))
        assert sample["time"]["effective_at"].endswith(offset)
        dst[day] = sample["time"]
        settings.tz = "UTC"
        assert edit(sample, title="Still historical")["time"] == dst[day]
        settings.tz = "Europe/Berlin"

    settings.tz = "UTC"
    changes = dict(body="Water level unchanged.")
    after = edit(before, **changes)
    assert after["time"] == before["time"] and after["context"] == before["context"]
    assert after["time"]["timezone"] == "Europe/Berlin"
    assert edit(date_only, body="Date only")["time"] == date_only["time"]
    assert date_only["time"]["effective_at"] is None
    with pytest.raises(HTTPException) as err:
        edit(before, title="Stale")
    assert err.value.status_code == 409 and err.value.detail["current_revision"] == 2
    # Reproduce the legacy full-payload bug, then exercise deliberate changes.
    shifted = edit(after, effective=payload["effective"])
    assert shifted["time"]["effective_at"] == "2026-12-16T09:10+00:00"
    changed = edit(shifted, effective=dict(date="2026-12-15", time="11:20"))
    assert changed["time"]["effective_at"] == "2026-12-15T11:20+00:00"
    assert edit(changed, effective=dict(date="2026-12-15", time=None))["time"]["precision"] == "date"

    archived = journal.get_item("je_0000000000000002", db)
    kept = edit(archived, body="Kept")
    assert kept["context"] == archived["context"]
    assert kept["context"]["node"]["availability"] == "deleted"
    assert kept["context"]["system"]["snapshot_name"] == "Trial Tower"
    assert kept["context"]["system"]["current_name"] == "Strawberry Tower"
    moved = edit(kept, scope=dict(type="garden", id="backyard"))
    assert moved["context"]["garden"]["entity_id"] == "backyard" and not moved["context"]["node"]
    with pytest.raises(HTTPException) as err:
        edit(moved, scope=dict(type="node", id="retired"))
    assert err.value.status_code == 404

    future = dict(payload, client_request_id="future", effective=dict(date="2026-12-19"))
    with pytest.raises(HTTPException) as err:
        create(future)
    assert err.value.status_code == 422
    expected = create(dict(future, subtype="expectation"))
    with pytest.raises(HTTPException) as err:
        edit(expected, subtype="care")
    assert err.value.status_code == 422
    converted = edit(expected, subtype="care", effective=dict(date="2026-12-10"))
    assert converted["subtype"] == "care"
    # Legacy DELETE without a revision remains accepted.
    journal.delete_entry(converted["item_id"], db)
    with pytest.raises(HTTPException) as err:
        journal.delete_entry(converted["item_id"], db)
    assert err.value.status_code == 404
    return dict(create=payload, before=before, patch=dict(expected_revision=1, **changes),
                after=after, explicit=changed["time"], dst=dst,
                utc=journal.journal_state(request, db))


def generate(directory):
    path = str(directory / "journal.db")
    run_migrations(path)
    db = SQLiteManager(path)
    try:
        ids = iter(range(1, 100))
        with patch.object(journal, "datetime", Clock), patch.object(
            journal, "secrets", SimpleNamespace(token_hex=lambda _: f"{next(ids):016x}")
        ):
            return exercise(db)
    finally:
        db.close()


def test_authoring_wire_and_historical_time(tmp_path):
    assert generate(tmp_path) == json.loads(WIRE.read_text())


def test_notes_only_after_timezone_change_over_http(tmp_path):
    from test_journal_api import ASGITestClient, create_app

    path = str(tmp_path / "http.db")
    run_migrations(path)
    app, db = create_app(path)
    wire = json.loads(WIRE.read_text())
    try:
        with patch.object(journal, "datetime", Clock), ASGITestClient(app) as client:
            project(db)
            created = client.post("/api/journal/entries", json=wire["create"])
            assert created.status_code == 201
            before = created.json()
            assert before["time"] == wire["before"]["time"]
            key = before["item_id"]
            app.state.settings.tz = "UTC"
            opened = client.get("/api/journal/items/" + key).json()
            assert opened == before
            assert set(wire["patch"]) == {"expected_revision", "body"}
            response = client.patch("/api/journal/entries/" + key, json=wire["patch"])
            assert response.status_code == 200
            after = client.get("/api/journal/items/" + key).json()
            assert after == response.json() == dict(wire["after"], item_id=key)
            assert after["time"] == before["time"]
            assert after["context"] == before["context"]
    finally:
        db.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        WIRE.write_text(json.dumps(generate(Path(tmp)), indent=2) + "\n")

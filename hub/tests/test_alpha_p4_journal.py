"""D-9 • P4.4a. Regenerate from hub/ with PYTHONPATH=. python tests/test_alpha_p4_journal.py."""
import json
import re
import tempfile
from datetime import date, datetime, timedelta
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import Response

from nodegarden.api import journal
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations


FILE = Path(__file__).resolve().parents[2] / "frontend/reference/manage/fixtures/journal-hub.json"
FOCUS_FILE = FILE.with_name("journal-focus.json")
NOW = "2026-12-16T22:55:00Z"  # Berlin 23:55, Pacific/Auckland already tomorrow


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime.fromisoformat(NOW).astimezone(tz)


def generate(directory):
    path = str(directory / "journal.db")
    run_migrations(path)
    db = SQLiteManager(path)
    try:
        with patch.object(journal, "datetime", Clock), patch.object(
            journal, "secrets", SimpleNamespace(token_hex=lambda _: f"{next(ids):016x}")
        ):
            ids = count(1)
            return project(db)
    finally:
        db.close()


def project(db):
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(
        settings=SimpleNamespace(tz="Europe/Berlin")
    )))
    conn = db.get_connection()
    conn.executescript(f"""
        INSERT INTO gardens VALUES ('terrace', 'Terrace Garden', NULL, 0, '{NOW}', '{NOW}');
        INSERT INTO gardens VALUES ('backyard', 'Backyard Garden', NULL, 1, '{NOW}', '{NOW}');
        INSERT INTO systems VALUES ('strawberry-tower', 'terrace', 'Trial Tower', '{NOW}', '{NOW}');
        INSERT INTO nodes (node_id, name, garden_id, system_id, provisioning_state,
          discovered_at, created_at, updated_at) VALUES
          ('90723C', 'Reservoir Node', 'terrace', 'strawberry-tower', 'provisioned', '{NOW}', '{NOW}', '{NOW}'),
          ('retired', 'Propagation Node', 'terrace', 'strawberry-tower', 'provisioned', '{NOW}', '{NOW}', '{NOW}');
    """)

    def window(month, **filters):
        start = date.fromisoformat(month + "-01")
        start -= timedelta(days=start.weekday())
        bounds = dict(date_from=start.isoformat(), date_to=(start + timedelta(days=41)).isoformat())
        params = dict(garden_id=None, system_id=None, node_id=None, subtype=None, event_type=None)
        return journal.list_items(request, db=db, **bounds, **(params | filters))

    def answers():
        windows = {month: window(month) for month in ("2026-11", "2026-12", "2027-01")}
        options = {m: journal.filter_options(request, db=db, **w["range"]) for m, w in windows.items()}
        return dict(state=journal.journal_state(request, db), windows=windows, options=options)

    def entry(day, subtype, title, body, scope="system", key="strawberry-tower", time=None):
        journal.create_entry(journal.CreateEntryRequest(
            client_request_id=title, subtype=subtype, title=title, body=body,
            effective=dict(date="2026-" + day, time=time), scope=dict(type=scope, id=key),
        ), request, Response(), db)

    first = answers()
    entry("11-17", "planting", "Planted strawberries", "Six young plants in the top pockets.")
    entry("12-04", "note", "Moved the seedlings", "Transferred the last tray to the tower.", "node", "retired")
    conn.execute("UPDATE nodes SET removed_at=? WHERE node_id='retired'", (NOW,))
    conn.execute("UPDATE systems SET name='Strawberry Tower'")
    conn.commit()
    entry("12-08", "care", "Watered the beds", "Watered after sunset.", "garden", "backyard", "17:40")
    entry("12-13", "observation", "First flower buds", "Two small buds near the top.", time="08:05")
    entry("12-13", "care", "Checked the roots", "White tips on the new roots.", time="08:40")
    entry("12-13", "note", "Winter light", "The terrace gets the most sun before noon.", "garden", "terrace")
    entry("12-13", "expectation", "First buds expected", "Look for buds near the crown.")
    entry("12-16", "nutrient_change", "Nutrient change", "Replaced the reservoir solution.", time="09:10")
    entry("12-19", "expectation", "First flowers", "The first buds should open this weekend.")
    entry("12-24", "expectation", "First fruit", "Look for tiny green berries.")
    for day, reason, title in [
        ("13", "rule_disabled", "Previous pH limit"),
        ("16", "measurement_recovered", "pH above limit"),
    ]:
        start = f"2026-12-{day}T09:25:00Z"
        conn.execute("""
            INSERT INTO alert_events (
              alert_event_id, node_id, measurement_id, alert_type, severity, title,
              lifecycle_status, resolution_source, closure_reason, triggered_at, last_triggered_at,
              resolved_at, created_at, generation_id, rule_name_snapshot
            ) SELECT ?, node_id, 'ph_a', 'threshold_breach', 'warning', ?, 'resolved', 'auto',
                ?, ?, ?, ?, ?, registration_generation, 'pH A upper limit'
              FROM nodes WHERE node_id='90723C'
        """, ("ph-" + day, title, reason, start, start, f"2026-12-{day}T10:42:00Z", start))
    conn.commit()
    history = answers()
    cases = [dict(event_type="manual"), dict(event_type="alerts"), dict(subtype="expectation"),
             dict(node_id="retired"), dict(system_id="strawberry-tower"), dict(garden_id="backyard")]
    checks = [dict(filters=f, ids=[i["item_id"] for i in window("2026-12", **f)["items"]]) for f in cases]
    conn.execute("ALTER TABLE alert_events RENAME TO unavailable")
    original = dict(instant=NOW, first=first, history=history, partial=answers(), checks=checks)
    conn.execute("ALTER TABLE unavailable RENAME TO alert_events")

    # Extra December cases are isolated from the accepted workspace. None
    # intersect the adjacent November or January six-week windows.
    entry("12-15", "note",
          "Winter growing notes for the terrace, the raised beds and the seedlings by the kitchen window",
          "The longest leaves are leaning towards the window. I turned the trays and moved the smallest "
          "seedlings to the front so they get the morning light.\n\n"
          "The terrace stayed damp after the rain, while the raised beds dried out by noon. "
          "I left the mulch in place and moved the spare pots under cover.",
          "global", None)
    entry("12-14", "observation", "Checked the reservoir", None, "node", "90723C")
    conn.execute("""
        INSERT INTO alert_events (
          alert_event_id, node_id, measurement_id, alert_type, severity, title,
          lifecycle_status, triggered_at, last_triggered_at, created_at, generation_id
        ) SELECT 'ph-open', node_id, 'ph_b', 'threshold_breach', 'warning', 'pH below limit',
            'open', ?, ?, ?, registration_generation FROM nodes WHERE node_id='90723C'
    """, ("2026-12-12T14:32:00Z",) * 3)
    december = window("2026-12")
    details = {
        row["item_id"]: journal.get_item(row["item_id"], db)
        for row in [*history["windows"]["2026-11"]["items"], *december["items"]]
        if row["item_type"] == "entry"
    }
    options = journal.filter_options(request, db=db, **december["range"])
    return original, dict(december=december, options=options, details=details)


def assert_frozen_journal(actual, frozen):
    """Compare the P4 wire exactly, accounting for the 024 evidence contract.

    The SQL seeds predate the snapshots. The connected evaluator sample also
    predates the simulated node's creation and cannot prove its placement.
    """
    registrations = {}

    def project_expected(value, observed):
        if isinstance(value, list):
            for before, after in zip(value, observed, strict=True):
                project_expected(before, after)
        if not isinstance(value, dict):
            return
        if value.get("entity_type") == "node" or (
            "entity_id" in value and value["entity_id"] in {"90723C", "90724A", "retired"}
        ):
            identity = observed["registration_id"]
            assert re.fullmatch("[0-9a-f]{64}", identity)
            value["registration_id"] = registrations.setdefault(value["entity_id"], identity)
        if "alert_episode" in value:
            value["context"].update(garden=None, system=None)
            value["context"]["node"]["snapshot_name"] = None
            value["alert_episode"].update(
                binding=None,
                opening_value=7.4 if value["item_id"] == "alert:ae_0000000000000001" else None,
            )
        if "subtypes" in value:
            value["timezone"] = "Europe/Berlin"
        for key, child in value.items():
            project_expected(child, observed[key])

    project_expected(frozen, actual)
    assert actual == frozen


def test_reference_matches_hub(tmp_path):
    original, focus = generate(tmp_path)
    expected = json.loads(FILE.read_text())
    # The alert-only node had its name inferred from the lifecycle row, and
    # the system filter previously picked up two unsupported placements.
    options = expected["history"]["options"]["2026-12"]["nodes"]
    next(n for n in options if n["entity_id"] == "90723C")["snapshot_name"] = None
    check = next(c for c in expected["checks"] if "system_id" in c["filters"])
    check["ids"].remove("alert:ph-13")
    check["ids"].remove("alert:ph-16")
    assert_frozen_journal(original, expected)
    assert_frozen_journal(focus, json.loads(FOCUS_FILE.read_text()))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        original, focus = generate(Path(tmp))
        for path, data in ((FILE, original), (FOCUS_FILE, focus)):
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")

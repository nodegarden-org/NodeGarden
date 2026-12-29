"""D-9 · P4.4c. Exact channel, moved entry and retired-node evidence."""
import json
import tempfile
from itertools import count
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import Response

from nodegarden.alerts.evaluator import AlertEvaluator
from nodegarden.api import journal
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from test_alpha_p4_journal import FILE, Clock, assert_frozen_journal, project

OUTPUT = FILE.with_name("journal-connected.json")


def generate(directory):
    path = str(directory / "connected.db")
    run_migrations(path)
    db = SQLiteManager(path)
    ids = count(1)
    try:
        with patch.object(journal, "datetime", Clock), patch.object(
            journal, "secrets", SimpleNamespace(token_hex=lambda _: f"{next(ids):016x}")
        ):
            project(db)
            return connected(db)
    finally:
        db.close()


def connected(db):
    conn = db.get_connection()
    seed = json.loads(FILE.with_name("workshop-seeds.json").read_text())["seeds"]
    node = next(n for s in seed if s["id"] == "household" for n in s["nodes"] if n["nodeId"] == "90723C")
    (channel,) = [c for c in node["channels"] if c["id"] == "ph_1"]
    state = SimpleNamespace(settings=SimpleNamespace(tz="Europe/Berlin"))
    request = SimpleNamespace(app=SimpleNamespace(state=state))
    # Capture the authored context before moving and renaming the node.
    conn.execute("UPDATE nodes SET garden_id='backyard', system_id=NULL, name='Trial Node' WHERE node_id='90723C'")
    conn.commit()
    moved = journal.create_entry(journal.CreateEntryRequest(
        client_request_id="prior-placement", title="Moved the probe", subtype="care",
        effective=dict(date="2026-12-11"), scope=dict(type="node", id="90723C")
    ), request, Response(), db)
    conn.execute("UPDATE nodes SET garden_id='terrace', system_id='strawberry-tower', name='Reservoir Node' WHERE node_id='90723C'")
    conn.execute("""
        INSERT INTO alert_events (alert_event_id, node_id, measurement_id, alert_type, severity, title,
          lifecycle_status, resolution_source, closure_reason, triggered_at, last_triggered_at,
          resolved_at, created_at, generation_id)
        SELECT 'retired-09', node_id, 'ph_1', 'threshold_breach', 'warning', 'Propagation pH',
          'resolved', 'auto', 'node_removed', '2026-12-09T10:00:00Z', '2026-12-09T10:00:00Z',
          '2026-12-09T12:00:00Z', '2026-12-09T10:00:00Z', registration_generation
        FROM nodes WHERE node_id='retired'
    """)
    conn.execute("""
        INSERT INTO alert_rules (alert_rule_id, name, measurement_id, severity, operator,
          threshold_value, scope_type, enabled, notify, created_at, updated_at)
        VALUES ('upper', 'Reservoir pH limit', ?, 'critical', 'gt', 7.2, 'global', 1, 0,
                '2026-12-01T00:00:00Z','2026-12-01T00:00:00Z')
    """, (channel["id"],))
    conn.commit()
    before = conn.execute("SELECT count(*) FROM journal_entries").fetchone()[0]
    with patch("nodegarden.alerts.evaluator.secrets", SimpleNamespace(token_hex=lambda _: "0000000000000001")), patch(
        "nodegarden.alerts.evaluator._now", return_value="2026-12-15T23:25:00Z"
    ), patch("nodegarden.alerts.lifecycle.now_iso", return_value="2026-12-15T23:25:00Z"):
        evaluator = AlertEvaluator(db)
        for value, instant in [(7.4, "2026-12-15T23:25:00Z"), (7.5, "2026-12-15T23:30:00Z"),
                               (6.9, "2026-12-16T00:42:00Z")]:
            evaluator.evaluate_measurement(node["nodeId"], channel["id"], value, instant)
    assert conn.execute("SELECT count(*) FROM journal_entries").fetchone()[0] == before
    # Generation continuity alone does not prove the physical instance.
    registration = conn.execute("""
        SELECT e.generation_id, n.registration_generation
        FROM alert_events e JOIN nodes n ON n.node_id = e.node_id
        WHERE e.alert_rule_id = 'upper' AND n.node_id = ? AND e.measurement_id = ?
    """, (node["nodeId"], channel["id"])).fetchone()
    assert registration[0] and registration[0] == registration[1]
    bounds = dict(date_from="2026-11-30", date_to="2027-01-10")

    def window():
        return journal.list_items(request, db=db, **bounds, garden_id=None, system_id=None,
                                  node_id=None, subtype=None, event_type=None)

    december = window()
    options = journal.filter_options(request, db=db, **bounds)
    state.settings.tz = "UTC"
    utc = window()
    return dict(
        channel={k: channel[k] for k in ("id", "measurement", "instanceKey")},
        node=node["nodeId"],
        december=december,
        options=options,
        moved=journal.get_item(moved["item_id"], db),
        utcAlerts=[i for i in utc["items"] if i["item_type"] == "alert"],
    )


def test_connected_history(tmp_path):
    answer = generate(tmp_path)
    assert_frozen_journal(answer, json.loads(OUTPUT.read_text()))
    alerts = {i["item_id"]: i for i in answer["december"]["items"] if i["item_type"] == "alert"}
    assert alerts["alert:ph-open"]["alert_episode"]["closure_reason"] == "rule_deleted"
    assert len(alerts) == 5 and all(i["allowed_actions"] == ["open"] for i in alerts.values())
    recovered = alerts["alert:ae_0000000000000001"]
    episode = recovered["alert_episode"]
    assert episode["triggered_at"] == "2026-12-15T23:25:00Z"
    assert episode["last_triggered_at"] == "2026-12-15T23:30:00Z"
    assert episode["resolved_at"] == "2026-12-16T00:42:00Z"
    assert episode["trigger_value"] == 7.5 and episode["closure_reason"] == "measurement_recovered"
    assert recovered["time"]["effective_date"] == "2026-12-16"
    assert next(i for i in answer["utcAlerts"] if i["item_id"] == recovered["item_id"])["time"]["effective_date"] == "2026-12-15"
    assert alerts["alert:retired-09"]["context"]["node"]["availability"] == "deleted"
    assert answer["moved"]["context"]["garden"]["entity_id"] == "backyard"
    assert answer["moved"]["context"]["node"]["current_name"] == "Reservoir Node"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        OUTPUT.write_text(json.dumps(generate(Path(directory)), indent=2, ensure_ascii=False) + "\n")

"""D-9 · P4.6. Read projections on a disposable copy of the Workshop seed.

From hub/ run PYTHONPATH=. python tests/test_alpha_p4_attention.py --write
"""
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from nodegarden.alerts import api
from nodegarden.api import garden_health, journal
from nodegarden.liveness.inventory import build_expected_measurement_inventory
import test_alpha_p4_configuration_fixtures as cfg
from test_alpha_p4_journal import Clock, NOW, assert_frozen_journal
from test_alpha_p4_reference_fixtures import FakeInflux

FILE = cfg.MANAGE / "attention-hub.json"
SEED = next(s for s in json.loads(cfg.SEEDS.read_text())["seeds"] if s["id"] == "household")
REQUEST = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=SimpleNamespace(tz="Europe/Berlin"))))


def pages(db, status, limit=3):
    cursor = {}
    while True:
        page = api.list_events(
            db=db, node_id=None, garden_id=None, system_id=None, severity=None,
            lifecycle_status=status, alert_rule_id=None, measurement_id=None, limit=limit,
            before_triggered_at=cursor.get("before_triggered_at"),
            before_alert_event_id=cursor.get("before_alert_event_id"),
        )
        yield page
        if not page["has_more"]:
            return
        cursor = page["next_cursor"]


def rules(db):
    return api.list_rules(None, None, None, None, db)


def seed(db):
    conn = db.get_connection()
    telemetry = []
    for node in SEED["nodes"]:
        if node["provisioning"] != "provisioned":
            continue
        cfg.seed_node(db, node)
        for channel in node["channels"]:
            telemetry.append(dict(node_id=node["nodeId"], measurement_id=channel["id"],
                                  time=NOW if node["readings"] == "current" else "2026-12-16T13:00:00Z"))
    cfg.add_node(db, "retired", name="Propagation Node", garden_id="terrace", system_id=None)
    conn.execute("UPDATE nodes SET removed_at=? WHERE node_id='retired'", (NOW,))
    conn.commit()
    return build_expected_measurement_inventory(conn, FakeInflux(telemetry), now=datetime.fromisoformat(NOW))


def add_open(db, index):
    # Each breach has its own rule. Equal start instants exercise both cursor fields.
    conn = db.get_connection()
    severity = "critical" if index == 2 else "warning"
    name = {1: "Cool reservoir", 2: "Water below target"}.get(index, f"Reservoir limit {index}")
    threshold = 20 + index / 10
    start = "2026-12-16T20:00:00Z" if index == 1 else "2026-12-16T21:00:00Z"
    conn.execute("""
        INSERT INTO alert_rules (alert_rule_id, name, measurement_id, severity, operator,
          threshold_value, scope_type, enabled, notify, created_at, updated_at)
        VALUES (?, ?, 'water_temp_1', ?, 'lt', ?, 'global', 1, 0, ?, ?)
    """, (f"lower-{index}", name, severity, threshold, start, start))
    conn.execute("""
        INSERT INTO alert_events (alert_event_id, alert_rule_id, node_id, measurement_id, alert_type,
          severity, title, trigger_value, threshold_context_json, lifecycle_status, triggered_at,
          last_triggered_at, created_at, generation_id)
        SELECT ?, ?, node_id, 'water_temp_1', 'threshold_breach', ?, ?, 19.8, ?, 'open', ?, ?, ?,
               registration_generation FROM nodes WHERE node_id='90723C'
    """, (f"cold-{index:03}", f"lower-{index}", severity, name,
          json.dumps(dict(operator="lt", threshold_value=threshold)), start, NOW, start))


def add_closed(db, key, reason, end, title, measurement="former_probe", node="90723C"):
    start = "2026-12-15T23:25:00Z" if key == "returned" else "2026-12-08T12:00:00Z"
    last = "2026-12-15T23:30:00Z" if key == "returned" else start
    db.get_connection().execute("""
        INSERT INTO alert_events (alert_event_id, node_id, measurement_id, alert_type,
          severity, title, trigger_value, threshold_context_json, lifecycle_status,
          resolution_source, closure_reason, triggered_at, last_triggered_at,
          resolved_at, created_at, generation_id)
        SELECT ?, node_id, ?, 'threshold_breach', 'warning', ?, 7.5, ?, 'resolved',
          ?, ?, ?, ?, ?, ?, registration_generation FROM nodes WHERE node_id=?
    """, (key, measurement, title, json.dumps(dict(operator="gt", threshold_value=7.2)),
          "user" if reason == "manual" else "auto", reason, start, last, end, start, node))


def project(db):
    conn = db.get_connection()
    inventory = seed(db)

    def assessment():
        view = garden_health.compute_garden_health(conn, inventory["items"], inventory["node_coverage"])
        return dict(generated_at=view["generated_at"], health=view["health"],
                    reason=view["completeness"]["primary_reason"])

    quiet = assessment()
    blank = list(pages(db, "open"))
    add_open(db, 1)
    initial = rules(db)
    single = list(pages(db, "open"))
    warning = assessment()
    impact = api.preview_rule_impact(api.RuleImpactPreviewRequest(
        measurement_id="water_temp_1", scope_type="global"), db)
    conn.commit()
    with patch.object(api, "_now", return_value=NOW):
        api.patch_rule("lower-1", api.PatchRuleRequest(notify=True), REQUEST, db)
        notifying = rules(db)
        api.patch_rule("lower-1", api.PatchRuleRequest(notify=False), REQUEST, db)
    assert list(pages(db, "open")) == single
    add_open(db, 2)
    pair = list(pages(db, "open"))
    critical = assessment()
    pair_rules = rules(db)
    for index in range(3, 13):
        add_open(db, index)
    many = list(pages(db, "open"))
    paged = assessment()
    add_closed(db, "returned", "measurement_recovered", "2026-12-16T00:42:00Z", "pH above target", "ph_1")
    add_closed(db, "disabled", "rule_disabled", "2026-12-14T12:00:00Z", "Earlier pH limit")
    add_closed(db, "removed", "node_removed", "2026-12-12T12:00:00Z", "Propagation pH", node="retired")
    recent = list(pages(db, "resolved"))
    for day, reason in enumerate(("manual", "rule_changed", "rule_deleted", "node_moved",
                                  "node_generation_changed", "topology_changed", "legacy_duplicate"), 10):
        add_closed(db, "prior-" + str(day), reason, f"2026-12-{day}T10:00:00Z", "Previous reservoir limit")
    # A former registration of an ID still visible in today's Workshop.
    # The journal must report only the original identity, without a live link.
    conn.execute("UPDATE node_lifecycle_history SET generation_number=2 WHERE node_id='90724A'")
    conn.execute("""
        INSERT INTO node_lifecycle_history (generation_id, node_id, generation_number, node_name,
          garden_id, garden_name, discovered_at, removed_at, created_at)
        VALUES ('prior-24a','90724A',1,'Trial probe','backyard','Backyard Garden',
          '2026-11-20T00:00:00Z','2026-12-14T10:00:00Z','2026-11-20T00:00:00Z')
    """)
    conn.execute("""
        UPDATE alert_events SET node_id='90724A', generation_id='prior-24a'
        WHERE closure_reason='node_generation_changed'
    """)
    closures = list(pages(db, "resolved"))
    for key, end in [("boundary", "2026-12-09T22:55:00Z"), ("outside", "2026-12-09T22:54:59Z"),
                     ("late-a", NOW), ("late-b", NOW)]:
        add_closed(db, key, "rule_changed", end, "Older pH rule")
    archive = list(pages(db, "resolved"))
    # Public event data has no registration ID. Bind only these two original
    # channels, requiring matching episode and current generation at recording.
    bound = {}
    node = next(n for n in SEED["nodes"] if n["nodeId"] == "90723C")
    for row in conn.execute("""
        SELECT DISTINCT e.measurement_id FROM alert_events e JOIN nodes n
        ON e.node_id=n.node_id AND e.generation_id=n.registration_generation
        WHERE e.node_id='90723C' AND e.measurement_id IN ('ph_1','water_temp_1')
    """):
        key = row[0]
        channel = next(c for c in node["channels"] if c["id"] == key)
        bound[key] = {k: channel[k] for k in ("id", "measurement", "instanceKey")}
    journal_rows = journal.list_items(REQUEST, db=db, date_from="2026-11-30", date_to="2027-01-10",
                                      garden_id=None, system_id=None, node_id=None, subtype=None,
                                      event_type="alerts")["items"]
    assert not conn.execute("SELECT count(*) FROM journal_entries").fetchone()[0]
    return dict(now=NOW, node=node["nodeId"], bound=bound, journal=journal_rows,
                pages=dict(blank=blank, single=single, pair=pair, many=many,
                           recent=recent, closures=closures, archive=archive),
                assessment=dict(quiet=quiet, warning=warning, critical=critical, paged=paged),
                rules=dict(initial=initial, notifying=notifying, pair=pair_rules, impact=impact, all=rules(db)))


def generate(directory):
    db = cfg._database(directory, SEED, NOW)
    try:
        with patch.object(journal, "datetime", Clock), patch.object(garden_health, "_now_iso", return_value=NOW):
            return project(db)
    finally:
        db.close()


def test_attention(tmp_path):
    data = generate(tmp_path)
    assert_frozen_journal(data, json.loads(FILE.read_text()))
    assert len(data["journal"]) == 26
    assert set(data["bound"]) == {"water_temp_1", "ph_1"}
    events = {e["alert_event_id"]: e for key in ("archive", "many")
              for page in data["pages"][key] for e in page["items"]}
    for item in data["journal"]:
        event = events[item["alert_episode"]["alert_event_id"]]
        assert all(event[key] == value for key, value in item["alert_episode"].items()
                   if key not in ("opening_value", "binding"))
        assert item["context"]["node"]["entity_id"] == event["node_id"]
        if event["closure_reason"] == "node_generation_changed":
            assert event["node_name"] == "Trial probe"
            assert item["context"]["node"]["availability"] == "deleted"
    assert all(item["allowed_actions"] == ["open"] for item in data["journal"])
    assert [v["health"]["status"] for v in data["assessment"].values()] == ["green", "yellow", "red", "red"]
    assert data["assessment"]["quiet"]["reason"]["type"] == "offline_node"


def test_limit_and_ties(tmp_path):
    db = cfg._database(tmp_path, SEED, NOW)
    try:
        seed(db)
        for index in range(1, 205):
            add_open(db, index)
        first, second = pages(db, "open", 200)
        assert len(first["items"]) == 200 and not second["has_more"]
        assert [e["alert_event_id"] for e in first["items"] + second["items"]] == [
            f"cold-{i:03}" for i in range(204, 0, -1)]
    finally:
        db.close()


if __name__ == "__main__" and sys.argv[1:] == ["--write"]:
    with tempfile.TemporaryDirectory() as directory:
        FILE.write_text(json.dumps(generate(Path(directory)), ensure_ascii=False, indent=2) + "\n")

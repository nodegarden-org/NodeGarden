"""Case 28: ingest a mixed MQTT backlog through all three production read models."""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

import ota_operation_fixtures as fixtures
import test_living_assessment as living
from nodegarden.alerts.evaluator import AlertEvaluator
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.ingestion import processor
from test_alert_lifecycle import RecordingNotifier, add_rule, event
from test_journal_api import ASGITestClient

BASE = datetime.fromisoformat(fixtures.NOW)
EPOCH = int(BASE.timestamp())


class SensorSeries:
    """Select LAST by stored timestamp from the real single-channel writes."""

    def __init__(self, generation):
        self.generation = generation
        self.points = {}
        self.fail_write = False

    def measurement_ref(self, name):
        return name

    def write_points(self, line):
        tags, fields, stamp = line.split()
        if tags.startswith("sensor_data,"):
            assert f"registration_generation={self.generation}" in tags
            if self.fail_write:
                return False
            self.points[int(stamp)] = dict(pair.split("=") for pair in fields.split(","))
            self.points[int(stamp)]["unit"] = dict(
                pair.split("=", 1) for pair in tags.split(",")[1:]
            ).get("unit")
        return True

    def query(self, query):
        assert 'LAST("uncalibrated")' in query and '"receipt_time"' in query
        if not self.points:
            return {"results": [{}]}
        stamp = max(self.points)
        fields = self.points[stamp]
        row = {
            "time": datetime.fromtimestamp(stamp / 1e9, tz=BASE.tzinfo).isoformat(),
            "value": float(fields["value"]),
            "receipt_time": fields["receipt_time"] == "true",
            "uncalibrated": fields["uncalibrated"] == "true",
            "unscaled": fields["unscaled"] == "true",
        }
        return {"results": [{"series": [{
            "tags": {"node_id": "n1", "measurement_id": living.MID, "unit": fields["unit"]},
            "columns": list(row), "values": [list(row.values())],
        }]}]}


@pytest.fixture
def hub(tmp_path, monkeypatch):
    db, _ = living.scenario(tmp_path, "19")
    db.get_connection().execute(
        "UPDATE alert_rules SET threshold_value=30, cooldown_seconds=600, notify=1"
    )
    series = SensorSeries(fixtures.generation(db))
    notifier = RecordingNotifier()

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return living.NOW

    monkeypatch.setattr(living, "NOW", BASE)
    monkeypatch.setattr(processor, "datetime", Clock)
    monkeypatch.setattr(processor, "time", SimpleNamespace(time=lambda: living.NOW.timestamp()))

    def advance(offset):
        living.NOW = BASE + timedelta(seconds=offset)

    def send(received, value, timestamp, *, relative=False, **extra):
        advance(received)
        payload = {
            "value": value, "unit": "°C", "runtime_mode": "continuous",
            "ts": timestamp if relative else EPOCH + timestamp, "time_relative": relative,
            "node_generation": series.generation, **extra,
        }
        processor.IngestionProcessor(
            db, series, alert_evaluator=AlertEvaluator(db, notifier=notifier),
        )._process(f"nodegarden/n1/{living.MID}", json.dumps(payload).encode())

    app = living.app_for(db, series, monkeypatch)
    app.state.settings = SimpleNamespace(tz="Europe/Berlin")

    def reconnect():
        nonlocal db
        path = db.get_connection().execute("PRAGMA database_list").fetchone()["file"]
        db.close()
        db = SQLiteManager(path)
        app.state.db = state.db = db

    with ASGITestClient(app) as client:
        def read():
            health = client.get("/api/garden-health").json()
            assessment = client.get("/api/nodes/n1/assessment").json()
            inventory = client.get("/api/nodes/n1/measurement-inventory").json()
            garden = health["gardens"][0]
            system = garden["systems"][0]
            item, = inventory["items"]
            for scope in (garden, system, system["nodes"][0], assessment, inventory):
                assert scope["living"] == health["living"]
            for key in ("status", "reason", "open_alert_count"):
                assert item["living"][key] == health["living"][key]
            return item

        state = SimpleNamespace(client=client, db=db, series=series, send=send, read=read, advance=advance,
                                notifier=notifier, reconnect=reconnect)
        yield state
    db.close()


def recovered(hub):
    hub.send(-120, 37, -120)
    hub.send(-60, 23, -60)
    assert hub.read()["living"]["status"] == "green"


def check_breach(item, offset, *, relative=False, current=True):
    assert item["living"]["open_alert_count"] == 0
    assert item["open_episodes"] == []
    if current:
        assert item["living"]["status"] == "red"
        assert item["living"]["reason"] == "threshold"
    else:
        assert item["living"]["status"] in {"neutral", "amber"}
        assert item["living"]["data_gap"]
    evidence = item["threshold_evidence"]
    assert evidence["value"] == 38
    assert datetime.fromisoformat(evidence["timestamp"]) == BASE + timedelta(seconds=offset)
    assert evidence["receipt_time"] is relative
    assert evidence["current"] is current
    if not relative:
        assert evidence["unit"] == "°C"


@pytest.mark.parametrize("first,relative,cooldown", [
    pytest.param(363.50, True, 600, id="late-first-batch"),
    pytest.param(361.80, True, 600, id="sixth-point"),
    pytest.param(363.50, False, 600, id="absolute-control"),
    pytest.param(363.50, True, None, id="no-cooldown-control"),
])
def test_buffered_normal_after_recurring_breach(hub, first, relative, cooldown):
    hub.db.get_connection().execute("UPDATE alert_rules SET cooldown_seconds=?", (cooldown,))
    recovered(hub)
    for index, stamp in enumerate((2, 62, 122, 182, 242)):
        hub.send(first + index / 100, 23, stamp, relative=relative)
    hub.send(363.55, 38, 362)
    snapshots = [hub.read()]
    hub.send(363.56, 23, 302, relative=relative)
    snapshots.append(hub.read())
    hub.advance(395)
    snapshots.append(hub.read())

    assert [item["living"]["status"] for item in snapshots] == ["red"] * 3
    # The original LAST point stays visible, even if a later packet's
    # receipt timestamp outranks the breach's physical timestamp.
    latest = [item["latest"]["value"] for item in snapshots]
    assert latest == ([23 if first > 362 else 38, 23, 23] if relative else [38] * 3)
    for item in snapshots:
        assert item["living"]["reason"] == ("threshold" if cooldown else "open_alert")
        assert item["living"]["open_alert_count"] == len(item["open_episodes"]) == int(not cooldown)
        if not cooldown:
            assert item["open_episodes"][0]["trigger_value"] == 38
        elif relative and item["latest"]["value"] == 23:
            check_breach(item, 362)
        else:
            assert item["latest"]["value"] == 38
            assert item.get("threshold_evidence") is None
    if relative:
        assert hub.series.points[max(hub.series.points)]["receipt_time"] == "true"

    hub.send(422, 39, 422)
    assert hub.read()["living"]["status"] == "red"
    hub.send(482, 24, 482)
    restored = hub.read()
    assert restored["living"]["status"] == "green"
    assert restored.get("threshold_evidence") is None
    expected = 1 if cooldown else 2
    assert [row["closure_reason"] for row in event(hub.db)] == ["measurement_recovered"] * expected
    assert [kind for kind, _ in hub.notifier.calls] == ["triggered", "resolved"] * expected


@pytest.mark.parametrize("order", ["before", "after", "after-then-breach", "clock-catches-up"])
def test_future_device_time_cannot_establish_recovery(hub, order):
    recovered(hub)
    if order == "before":
        hub.send(95, 23, 1000)
    hub.send(100, 38, 100)
    if order != "before":
        hub.send(110, 23, 115 if order == "clock-catches-up" else 1000)
    if order == "after-then-breach":
        hub.send(120, 39, 120)
    hub.advance(125)
    assert hub.read()["living"]["status"] == "red"
    hub.send(126, 23, 3, relative=True)
    assert hub.read()["living"]["status"] == "red"
    hub.send(130, 24, 130)
    assert hub.read()["living"]["status"] == "green"
    assert [kind for kind, _ in hub.notifier.calls] == ["triggered", "resolved"]


def test_future_breach_remains_visible_with_receipt_time(hub):
    recovered(hub)
    hub.send(100, 38, 1000)
    hub.send(101, 23, 3, relative=True)
    check_breach(hub.read(), 100, relative=True)
    assert hub.series.points[max(hub.series.points)]["receipt_time"] == "true"
    hub.send(102, 24, 102)
    assert hub.read()["living"]["status"] == "green"
    assert [kind for kind, _ in hub.notifier.calls] == ["triggered", "resolved"]


@pytest.mark.parametrize("skew", [-1, 0, 1])
def test_sensor_clock_boundary_with_open_episode(hub, skew):
    hub.db.get_connection().execute("UPDATE alert_rules SET cooldown_seconds=NULL")
    hub.send(100, 38, 100)
    hub.send(110, 23, 110 + skew)
    item = hub.read()
    assert item["living"]["status"] == ("red" if skew > 0 else "green")
    last = max(hub.series.points)
    assert last == (EPOCH + 110 + min(skew, 0)) * 1_000_000_000
    assert hub.series.points[last]["receipt_time"] == ("true" if skew > 0 else "false")
    assert event(hub.db)[0]["lifecycle_status"] == ("open" if skew > 0 else "resolved")
    hub.send(120, 24, 120)
    assert hub.read()["living"]["status"] == "green"
    assert [kind for kind, _ in hub.notifier.calls] == ["triggered", "resolved"]


def test_reconnect_and_age_do_not_prove_recovery(hub):
    recovered(hub)
    hub.send(363.55, 38, 362)
    hub.send(363.56, 23, 302, relative=True)
    hub.reconnect()
    # Cooldown ended at +480. The breach is current through +602 inclusive.
    hub.advance(602)
    check_breach(hub.read(), 362)
    # LAST is still technically fresh but cannot renew or clear the breach.
    hub.advance(603)
    item = hub.read()
    assert item["state"] == "ok"
    check_breach(item, 362, current=False)
    hub.advance(604)
    check_breach(hub.read(), 362, current=False)
    hub.send(605, 24, 605)
    assert hub.read()["living"]["status"] == "green"


@pytest.mark.parametrize("missing", [False, True], ids=["older-point", "empty-series"])
def test_cooldown_breach_survives_failed_influx_write(hub, missing):
    recovered(hub)
    hub.series.fail_write = True
    hub.send(90, 38, 90)
    hub.series.fail_write = False
    assert len(hub.series.points) == 2
    if missing:
        hub.series.points.clear()
    hub.reconnect()
    item = hub.read()
    if missing:
        assert item["latest"] is None
    else:
        assert item["latest"]["value"] == 23
    check_breach(item, 90)
    hub.send(95, 24, 95)
    assert hub.read()["living"]["status"] == "green"


@pytest.mark.parametrize("relative", [False, True], ids=["same-instant", "unknown-boot"])
def test_ambiguous_normal_cannot_clear_breach(hub, relative):
    recovered(hub)
    hub.send(100, 38, 4 if relative else 100, relative=relative)
    # Either overwrite the same Influx point or send a larger, incomparable uptime.
    hub.send(101, 23, 300 if relative else 100, relative=relative)
    item = hub.read()
    assert item["latest"]["value"] == 23
    check_breach(item, 100, relative=relative)
    hub.send(102, 24, 102)
    assert hub.read()["living"]["status"] == "green"


@pytest.mark.parametrize("repeated", [False, True], ids=["delayed-first-copy", "replay"])
def test_late_breach_before_confirmed_recovery_cannot_revive(hub, repeated):
    recovered(hub)
    if repeated:
        hub.send(362, 38, 362)
        assert hub.read()["living"]["status"] == "red"
    hub.send(422, 24, 422)
    assert hub.read()["living"]["status"] == "green"
    hub.send(423, 38, 362)
    hub.send(424, 23, 302, relative=True)
    item = hub.read()
    assert item["living"]["status"] == "green"
    assert item.get("threshold_evidence") is None
    assert [kind for kind, _ in hub.notifier.calls] == ["triggered", "resolved"]


def test_lower_priority_cooldown_never_replaces_active_critical_trigger(hub):
    hub.db.get_connection().execute("UPDATE alert_rules SET severity='warning'")
    recovered(hub)
    hub.send(100, 38, 100)
    add_rule(hub.db, rule_id="low", measurement_id=living.MID)
    hub.db.get_connection().execute(
        "UPDATE alert_rules SET operator='lt', name='Cold' WHERE alert_rule_id='low'"
    )
    hub.send(101, 8, 3, relative=True)
    item = hub.read()
    assert item["living"]["status"] == "red"
    assert item["living"]["reason"] == "open_alert"
    assert item["open_episodes"][0]["trigger_value"] == item["latest"]["value"] == 8
    assert item.get("threshold_evidence") is None


@pytest.mark.parametrize("offset", [100, 100.1])
def test_relative_breach_stays_receipt_time_even_when_last(hub, offset):
    recovered(hub)
    hub.send(offset, 38, 2, relative=True)
    check_breach(hub.read(), 100, relative=True)


@pytest.mark.parametrize("extra", [{"unit": "°F"}, {"uncalibrated": True}, {"unscaled": True}])
def test_incomparable_sample_cannot_confirm_recovery(hub, extra):
    recovered(hub)
    hub.send(100, 38, 100)
    hub.send(110, 23, 110, **extra)
    hub.send(120, 23, 3, relative=True)
    check_breach(hub.read(), 100)
    hub.send(130, 24, 130)
    assert hub.read()["living"]["status"] == "green"


def test_cooldown_edit_cannot_rewind_unresolved_breach(hub):
    recovered(hub)
    hub.send(100, 38, 100)
    hub.db.get_connection().execute("UPDATE alert_rules SET cooldown_seconds=NULL")
    hub.send(110, 35, 50)
    hub.send(111, 24, 60)
    hub.send(112, 23, 3, relative=True)
    check_breach(hub.read(), 100)
    assert len(event(hub.db)) == 1
    hub.send(120, 24, 120)
    assert hub.read()["living"]["status"] == "green"


def test_attention_cannot_certify_an_old_green_snapshot_during_cooldown(hub):
    recovered(hub)

    def revision():
        window = hub.client.get("/api/alerts/attention").json()
        health = hub.client.get("/api/garden-health").json()
        assert window["active"]["total"] == 0
        assert window["attention_revision"] == health["attention_revision"]
        assert health["attention_revision"]
        return health["attention_revision"]

    original = revision()
    hub.send(100, 38, 100)
    breach = revision()
    assert breach != original
    hub.send(110, 23, 1, relative=True)
    assert revision() == breach
    hub.send(120, 24, 120)
    assert revision() == original
    hub.send(130, 24, 130)
    assert revision() == original


@pytest.mark.parametrize("order", ["wrong-unit-first", "relative-only", "relative-repeat"])
def test_wrong_unit_cannot_clear_or_preempt_a_cooldown_breach(hub, order):
    recovered(hub)
    if order == "wrong-unit-first":
        hub.send(110, 23, 110, unit="°F")
        hub.send(111, 38, 100)
    else:
        if order == "relative-repeat":
            hub.send(99, 37, 99)
        hub.send(100, 38, 3, relative=True)
        hub.send(110, 23, 110, unit="°F")
    assert hub.read()["living"]["status"] == "red"
    hub.send(120, 23, 4, relative=True)
    item = hub.read()
    check_breach(item, 100, relative=order != "wrong-unit-first")
    assert item["threshold_evidence"]["unit"] == "°C"
    hub.send(130, 24, 130)
    assert hub.read()["living"]["status"] == "green"
    assert [kind for kind, _ in hub.notifier.calls] == ["triggered", "resolved"]


@pytest.mark.parametrize("offset,cooldown,expected", [
    (-60, 600, "red"), (-61, 600, "green"), (-60, None, "green"),
])
def test_at_recovery_boundary_only_cooldown_keeps_a_conflict(hub, offset, cooldown, expected):
    hub.db.get_connection().execute("UPDATE alert_rules SET cooldown_seconds=?", (cooldown,))
    recovered(hub)  # First episode closed at -60.
    hub.send(99, 38, offset)
    hub.send(100, 23, 3, relative=True)
    item = hub.read()
    assert item["living"]["status"] == expected
    assert item["open_episodes"] == []
    if expected == "red":
        check_breach(item, -60)
    assert len(event(hub.db)) == 1
    assert [kind for kind, _ in hub.notifier.calls] == ["triggered", "resolved"]
    hub.send(102, 24, 102)
    assert hub.read()["living"]["status"] == "green"


def test_combined_warning_preserves_gap_from_expired_critical_evidence(hub):
    add_rule(hub.db, rule_id="low", measurement_id=living.MID, cooldown=600)
    hub.db.get_connection().execute(
        "UPDATE alert_rules SET operator='lt', severity='warning', name='Cold' "
        "WHERE alert_rule_id='low'"
    )
    hub.send(-120, 37, -120)
    hub.send(-90, 5, -90)
    hub.send(-60, 23, -60)
    hub.send(100, 38, 100)
    hub.send(180, 6, 3, relative=True)
    hub.send(200, 23, 9, relative=True)
    hub.advance(341)
    item = hub.read()
    assert item["living"]["status"] == "amber"
    assert item["living"]["data_gap"]
    assert item["threshold_evidence"]["value"] == 6


def test_extended_cooldown_does_not_replace_a_newer_confirmed_normal(hub):
    recovered(hub)
    hub.send(500, 22, 500)
    hub.send(510, 24, 510)
    hub.db.get_connection().execute("UPDATE alert_rules SET cooldown_seconds=1200")
    hub.send(520, 38, 505)
    item = hub.read()
    assert item["living"]["status"] == "green"
    assert item["latest"]["value"] == 24
    assert item["threshold_evidence"] is None
    hub.reconnect()
    hub.send(521, 23, 3, relative=True)
    assert hub.read()["living"]["status"] == "green"


@pytest.mark.parametrize("other", ["°F", None])
def test_incompatible_pair_cannot_replace_then_clear_known_breach(hub, other):
    recovered(hub)
    hub.send(100, 38, 100)
    # A second apparent breach must not switch the unit of a known fact.
    hub.send(110, 41, 110, unit=other)
    hub.send(120, 23, 120, unit=other)
    after_pair = hub.read()
    hub.send(121, 23, 3, relative=True)
    after_buffer = hub.read()
    hub.send(130, 24, 130)
    assert [after_pair["living"]["status"], after_buffer["living"]["status"]] == ["red", "red"]
    check_breach(after_pair, 100)
    check_breach(after_buffer, 100)
    assert hub.read()["living"]["status"] == "green"
    assert [kind for kind, _ in hub.notifier.calls] == ["triggered", "resolved"]


def test_known_output_can_replace_incompatible_first_breach(hub):
    recovered(hub)
    hub.send(90, 41, 90, unit="°F")
    hub.send(100, 38, 100)
    hub.send(110, 23, 110, unit="°F")
    check_breach(hub.read(), 100)
    hub.send(120, 24, 120)
    assert hub.read()["living"]["status"] == "green"


def test_delayed_compatible_breach_after_foreign_unit(hub):
    recovered(hub)
    hub.send(110, 41, 110, unit="°F")
    hub.send(111, 38, 100)
    hub.send(112, 23, 112, unit="°F")
    hub.send(120, 23, 3, relative=True)
    check_breach(hub.read(), 100)


@pytest.mark.parametrize("unit", ["°F", None])
def test_open_episode_requires_compatible_recovery(hub, unit):
    hub.db.get_connection().execute("UPDATE alert_rules SET cooldown_seconds=NULL")
    hub.send(100, 38, 100)
    hub.send(110, 23, 110, unit=unit)
    assert hub.read()["living"]["status"] == "red"
    assert event(hub.db)[0]["lifecycle_status"] == "open"
    hub.send(120, 24, 120)
    assert hub.read()["living"]["status"] == "green"
    assert [kind for kind, _ in hub.notifier.calls] == ["triggered", "resolved"]


def test_wrong_unit_pair_after_expiry_cannot_replace_suppressed_breach(hub):
    recovered(hub)
    hub.send(400, 38, 400)
    hub.send(490, 41, 490, unit="°F")
    hub.send(499, 23, 499, unit="°F")
    hub.send(500, 23, 4, relative=True)
    check_breach(hub.read(), 400)
    assert len(event(hub.db)) == 1


def test_impossible_normal_cannot_silence_next_episode(hub):
    recovered(hub)
    hub.send(100, 38, 100)
    hub.send(110, 23, 86400)
    hub.reconnect()
    hub.send(500, 39, 500)
    assert hub.read()["living"]["reason"] == "open_alert"
    assert [kind for kind, _ in hub.notifier.calls] == ["triggered", "resolved", "triggered"]


def test_an_older_fractional_point_cannot_clear_a_failed_write(hub):
    recovered(hub)
    hub.send(100.95, 23, 100.80)
    hub.series.fail_write = True
    hub.send(101.05, 38, 100.90)
    assert hub.read()["living"]["status"] == "red"


def test_boolean_is_not_a_numeric_recovery(hub):
    recovered(hub)
    hub.send(100, 38, 100)
    hub.send(110, False, 110)
    hub.send(120, 23, 4, relative=True)
    check_breach(hub.read(), 100)

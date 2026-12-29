"""Unscaled analog provisioning.

analog_soil / generic_analog may be provisioned BEFORE their scaling range is
known. Requiring anchors up front was circular: you needed live raw readings to
pick the anchors, and you could not get readings without the anchors. The
device now runs unscaled, publishes raw evidence, and the Hub reports
SCALING_REQUIRED until the user sets the range from Node Detail.
"""

from nodegarden.node_detail.service import build_measurement_inventory
from nodegarden.onboarding.config_validator import validate
from test_analog_truth import (
    NOW,
    SCALED_SOIL_PARAMS,
    FakeInflux,
    NoSessions,
    add_node,
    make_db,
)


def test_soil_without_params_validates_and_reports_scaling_required(tmp_path):
    soil = {"type": "analog_soil", "pin": 34}
    assert validate({
        "power_policy": "wired",
        "devices": {"soil_1": soil},
        "intervals": {"soil_1": 60},
    }) == []

    db = make_db(tmp_path)
    add_node(db, "n1", {"soil_1": soil})
    influx = FakeInflux([{
        "node_id": "n1", "measurement_id": "soil_1", "unit": None,
        "value": None, "raw": 2311, "unscaled": True,
    }])

    item = build_measurement_inventory(
        db.get_connection(), influx, NoSessions(), "n1", generated_at=NOW
    ).response.items[0]

    assert item.interpretation == "SCALING_REQUIRED"
    assert item.semantically_assessable is False
    assert item.latest.value is None
    assert item.latest.raw == 2311
    assert item.latest.unscaled is True
    # No fake "%" is invented before the range is set.
    assert item.unit is None


def test_applying_scaling_params_makes_soil_ready(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", {
        "soil_1": {"type": "analog_soil", "pin": 34, "params": SCALED_SOIL_PARAMS}
    })
    influx = FakeInflux([{
        "node_id": "n1", "measurement_id": "soil_1", "unit": "%",
        "value": 62.0, "raw": 1000, "unscaled": False,
    }])

    item = build_measurement_inventory(
        db.get_connection(), influx, NoSessions(), "n1", generated_at=NOW
    ).response.items[0]

    assert item.interpretation == "READY"
    assert item.unit == "%"
    assert item.latest.value == 62.0


def test_scaling_action_is_offered_for_soil_and_blocked_for_ph(tmp_path):
    db = make_db(tmp_path)
    add_node(db, "n1", {
        "soil_1": {"type": "analog_soil", "pin": 34},
        "ph_1": {"type": "analog_ph", "pin": 35},
    })

    response = build_measurement_inventory(
        db.get_connection(), FakeInflux(), NoSessions(), "n1", generated_at=NOW
    ).response
    actions = {action.device_id: action for action in response.device_actions}

    assert actions["soil_1"].scaling.availability == "immediate"
    assert actions["ph_1"].scaling.availability == "blocked"
    assert actions["ph_1"].scaling.reason_code == "unsupported_capability"
    assert actions["ph_1"].calibration.availability == "immediate"
    assert actions["soil_1"].calibration.availability == "blocked"



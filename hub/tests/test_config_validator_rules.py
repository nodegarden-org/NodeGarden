"""Device-type validator rules and their HTTP API wiring.

These branches decide whether a config reaches a node at all. A validator
that wrongly accepts a pin assignment produces a node that measures nothing
and cannot be healed from the UI, so each rejection path is asserted by its
error code rather than by "returns some error".

Ported from the pre-pytest standalone validator and config E2E scripts.
"""

import pytest
from fastapi import FastAPI

from nodegarden.boards.catalog import pin_map as canonical_pin_map
from nodegarden.boards.model import project_pin_map
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.onboarding.api import router as onboarding_router
from nodegarden.onboarding.config_validator import (
    derive_measurement_ids,
    normalize,
    serialize_canonical,
    validate,
)
from test_journal_api import ASGITestClient


# The real seeded DevKit pin map, not a copy of it. A hand-maintained subset
# here is how the tests kept agreeing with a validator that disagreed with the
# board: it recorded GPIO2/GPIO4 as having no ADC when both are ADC2 channels.
PIN_MAP = project_pin_map(canonical_pin_map("bp_devkit30"))

CREATED = "2026-06-21T12:00:00Z"


@pytest.fixture
def config_client(tmp_path):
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
           provisioning_state, has_camera, psram_size,
           discovered_at, created_at, updated_at)
           VALUES ('n1', 'Node', 'g1', 'bp_devkit30', 'onboarding', 0, 0,
                   ?, ?, ?)""",
        (CREATED, CREATED, CREATED),
    )
    conn.execute(
        """INSERT INTO node_config_state (node_id, sync_status, created_at,
           updated_at) VALUES ('n1', 'unknown', ?, ?)""",
        (CREATED, CREATED),
    )
    app = FastAPI()
    app.state.db = db
    app.include_router(onboarding_router)
    with ASGITestClient(app) as client:
        yield client


def codes(devices, intervals=None):
    """Validate one device map and return the set of error codes."""
    if intervals is None:
        intervals = {device_id: 30 for device_id in devices}
    config = normalize({"devices": devices, "intervals": intervals})
    return {error["code"] for error in validate(config, pin_map=PIN_MAP)}


# ── measurement_id derivation ──────────────────────────────────

def test_single_output_device_derives_its_own_device_id():
    assert derive_measurement_ids("ph_1", "analog_ph") == ["ph_1"]


def test_bmp280_derives_temperature_and_pressure_but_no_humidity():
    assert derive_measurement_ids("air_1", "bmp280") == [
        "air_temp_1", "pressure_1"
    ]


def test_bme280_adds_humidity_to_the_bmp280_outputs():
    assert derive_measurement_ids("air_1", "bme280") == [
        "air_temp_1", "humidity_1", "pressure_1"
    ]


def test_derivation_uses_the_trailing_index_and_ignores_the_prefix():
    assert derive_measurement_ids("bmp280_2", "bmp280") == [
        "air_temp_2", "pressure_2"
    ]


def test_multi_output_device_without_trailing_index_derives_nothing():
    assert derive_measurement_ids("air", "bmp280") is None


# ── device types ───────────────────────────────────────────────

def test_i2c_device_needs_no_pin():
    assert codes({"air_1": {"type": "bmp280"}}) == set()


def test_bh1750_is_a_valid_single_output_i2c_device():
    assert codes({"lux_1": {"type": "bh1750"}}) == set()


def test_renamed_legacy_type_is_rejected_as_unknown():
    # "analog_generic" was renamed to "generic_analog"; the old spelling must
    # not silently validate.
    assert "unknown_type" in codes({"x_1": {"type": "analog_generic", "pin": 34}})


def test_unrecognised_type_is_rejected_as_unknown():
    assert "unknown_type" in codes({"x_1": {"type": "flux_capacitor", "pin": 34}})


# ── analog scaling params ──────────────────────────────────────

def test_analog_soil_without_params_is_accepted_as_unscaled():
    # Provisioning must not require anchors that can only be captured from a
    # running node. The device reads raw and reports SCALING_REQUIRED instead.
    assert codes({"soil_1": {"type": "analog_soil", "pin": 34}}) == set()


def test_generic_analog_without_params_is_accepted_as_unscaled():
    assert codes({"g_1": {"type": "generic_analog", "pin": 34}}) == set()


def test_analog_soil_with_empty_params_is_accepted_as_unscaled():
    assert codes(
        {"soil_1": {"type": "analog_soil", "pin": 34, "params": {}}}
    ) == set()


def test_generic_analog_with_partial_params_is_missing_params():
    # Params that ARE supplied must be complete — a half-filled anchor set
    # would silently degrade into a wrong scale.
    assert "missing_params" in codes(
        {"g_1": {"type": "generic_analog", "pin": 34, "params": {"v_min": 0.5}}}
    )


def test_non_increasing_voltage_range_is_invalid():
    assert "invalid_params" in codes({"g_1": {
        "type": "generic_analog", "pin": 34,
        "params": {"v_min": 3.0, "v_max": 1.0,
                   "out_min": 0, "out_max": 100, "unit": "%"},
    }})


def test_zero_width_output_range_is_invalid():
    assert "invalid_params" in codes({"g_1": {
        "type": "generic_analog", "pin": 34,
        "params": {"v_min": 0.5, "v_max": 3.0,
                   "out_min": 50, "out_max": 50, "unit": "%"},
    }})


def test_inverted_output_range_is_valid():
    # A capacitive soil sensor reads higher when dry, so out_min > out_max is
    # the normal case, not an error.
    assert codes({"soil_1": {
        "type": "analog_soil", "pin": 34,
        "params": {"v_min": 0.5, "v_max": 3.0,
                   "out_min": 100, "out_max": 0, "unit": "%"},
    }}) == set()


def test_empty_unit_is_invalid():
    assert "invalid_params" in codes({"g_1": {
        "type": "generic_analog", "pin": 34,
        "params": {"v_min": 0.5, "v_max": 3.0,
                   "out_min": 0, "out_max": 100, "unit": ""},
    }})


# ── digital params ─────────────────────────────────────────────

def test_float_switch_accepts_pull_and_inverted():
    assert codes({"float_1": {
        "type": "float_switch", "pin": 2,
        "params": {"pull": "up", "inverted": True},
    }}) == set()


def test_generic_digital_params_are_optional():
    assert codes({"d_1": {"type": "generic_digital", "pin": 2}}) == set()


def test_unknown_pull_value_is_invalid():
    assert "invalid_params" in codes({
        "d_1": {"type": "generic_digital", "pin": 2,
                "params": {"pull": "sideways"}},
    })


def test_non_boolean_inverted_is_invalid():
    assert "invalid_params" in codes({
        "d_1": {"type": "generic_digital", "pin": 2,
                "params": {"inverted": "yes"}},
    })


# ── pin compatibility ──────────────────────────────────────────

def test_digital_device_on_input_only_pin_is_rejected():
    assert "not_digital_capable" in codes(
        {"d_1": {"type": "generic_digital", "pin": 34}}
    )


def test_analog_device_on_adc2_pin_is_rejected():
    # ADC2 is unusable while WiFi is active, so analog assignments are
    # restricted to ADC1 regardless of what the pin can do electrically.
    assert "adc2_not_allowed" in codes(
        {"ph_1": {"type": "analog_ph", "pin": 25}}
    )


def test_analog_device_on_digital_only_pin_is_rejected():
    # GPIO18 has no ADC channel at all — not "an ADC we decline to use".
    assert "not_analog_capable" in codes(
        {"ph_1": {"type": "analog_ph", "pin": 18}}
    )


def test_adc2_pins_are_rejected_as_adc2_not_as_non_analog():
    """GPIO2 and GPIO4 are ADC2_CH2/CH0; the board once recorded adc: null.

    Both rejections refuse the assignment, so the difference never showed up
    as a bug — but "this pin has no ADC" and "this pin's ADC is unusable while
    Wi-Fi is on" are different facts, and Pro Mode has to tell them apart.
    """
    assert codes({"ph_1": {"type": "analog_ph", "pin": 2}}) == {"adc2_not_allowed"}
    assert codes({"ph_1": {"type": "analog_ph", "pin": 4}}) == {"adc2_not_allowed"}


def test_pin_absent_from_the_board_is_rejected():
    assert "invalid_pin" in codes({"ph_1": {"type": "analog_ph", "pin": 99}})


def test_restricted_pin_is_rejected_with_its_reason():
    """Physically present, deliberately not offered — a different answer to
    "why not" than "that pin does not exist"."""
    assert codes({"d_1": {"type": "generic_digital", "pin": 12}}) == {
        "pin_restricted"
    }
    assert codes({"d_1": {"type": "generic_digital", "pin": 21}}) == {
        "pin_restricted"
    }


def test_analog_device_on_adc1_input_only_pin_is_valid():
    assert codes({"ph_1": {"type": "analog_ph", "pin": 35}}) == set()


# ── measurement_id collisions ──────────────────────────────────

def test_two_devices_deriving_the_same_measurement_ids_collide():
    # bme280 "air_1" and bmp280 "air2_1" both emit air_temp_1 and pressure_1.
    assert "measurement_id_collision" in codes({
        "air_1": {"type": "bme280"},
        "air2_1": {"type": "bmp280"},
    })


def test_same_device_types_on_different_indices_do_not_collide():
    assert codes({
        "air_1": {"type": "bme280"},
        "air_2": {"type": "bmp280"},
    }) == set()


# ── canonical serialization ────────────────────────────────────

def test_param_key_order_does_not_change_the_canonical_form():
    # Config identity drives revision creation: a reordered params dict must
    # not look like a content change.
    ordered = {"devices": {"g_1": {
        "type": "generic_analog", "pin": 34,
        "params": {"unit": "%", "v_min": 0.5, "v_max": 3.0,
                   "out_min": 0, "out_max": 100},
    }}, "intervals": {"g_1": 30}}
    shuffled = {"devices": {"g_1": {
        "pin": 34, "type": "generic_analog",
        "params": {"out_max": 100, "out_min": 0, "v_max": 3.0,
                   "v_min": 0.5, "unit": "%"},
    }}, "intervals": {"g_1": 30}}
    assert serialize_canonical(ordered) == serialize_canonical(shuffled)


# ── HTTP API wiring ───────────────────────────────────────────

def test_validate_endpoint_uses_the_nodes_seeded_board_pin_map(config_client):
    response = config_client.post("/api/nodes/n1/config/validate", json={
        "power_policy": "wired",
        "devices": {"ph_1": {"type": "analog_ph", "pin": 25}},
        "intervals": {"ph_1": 30},
    })

    assert response.status_code == 200
    assert response.json()["valid"] is False
    assert {error["code"] for error in response.json()["errors"]} >= {
        "adc2_not_allowed"
    }


def test_config_push_accepts_analog_soil_without_scaling_params(config_client):
    """Unscaled provisioning: the whole point is to break the circular flow
    where anchors were needed before the sensor could ever produce a reading."""
    response = config_client.post("/api/nodes/n1/config", json={
        "power_policy": "wired",
        "devices": {"soil_1": {"type": "analog_soil", "pin": 34}},
        "intervals": {"soil_1": 30},
    })

    assert response.status_code == 201, response.text
    device = response.json()["desired_config"]["devices"]["soil_1"]
    # No fake default anchors are invented on the way through.
    assert device.get("params") in (None, {})


def test_config_push_rejects_incomplete_analog_scaling_params(config_client):
    response = config_client.post("/api/nodes/n1/config", json={
        "power_policy": "wired",
        "devices": {
            "soil_1": {"type": "analog_soil", "pin": 34,
                       "params": {"v_min": 100, "v_max": 3000}},
        },
        "intervals": {"soil_1": 30},
    })

    assert response.status_code == 422
    assert {error["code"] for error in response.json()["detail"]["errors"]} >= {
        "missing_params"
    }


def test_config_push_preserves_an_inverted_analog_scale(config_client):
    params = {
        "v_min": 0.5,
        "v_max": 3.0,
        "out_min": 100,
        "out_max": 0,
        "unit": "%",
    }
    response = config_client.post("/api/nodes/n1/config", json={
        "power_policy": "wired",
        "devices": {
            "soil_1": {"type": "analog_soil", "pin": 34, "params": params}
        },
        "intervals": {"soil_1": 30},
    })

    assert response.status_code == 201, response.text
    assert response.json()["desired_config"]["devices"]["soil_1"]["params"] == (
        params
    )

from datetime import datetime, timedelta, timezone

import pytest

from nodegarden.liveness.calculation import calculate_liveness


NOW = datetime(2026, 8, 1, 12, 0, tzinfo=timezone.utc)
SETTINGS = {"multiplier": 2, "offline_grace_seconds": 120}


def ago(seconds):
    return NOW - timedelta(seconds=seconds)


def config(*, power_policy="wired", devices=None, intervals=None, camera=None):
    return {
        "power_policy": power_policy,
        "devices": devices or {},
        "intervals": intervals if intervals is not None else {},
        "camera": camera,
    }


def calculate(*, node_state=None, applied_config=None, readings=None,
              errors=None, calibrating=()):
    return calculate_liveness(
        node_state=node_state or {"last_seen_at": NOW, "runtime_mode": "continuous"},
        applied_config=applied_config,
        now=NOW,
        settings=SETTINGS,
        latest_measurement_times=readings,
        latest_error_times=errors,
        calibrating_device_ids=calibrating,
    )


@pytest.mark.parametrize(
    ("last_seen_age", "expected"),
    [(0, "online"), (720, "online"), (721, "stale"), (2159, "stale"), (2160, "offline")],
)
def test_node_status_boundaries(last_seen_age, expected):
    result = calculate(
        node_state={"last_seen_at": ago(last_seen_age), "runtime_mode": "continuous"},
        applied_config=config(devices={"soil_1": {"type": "analog_soil"}},
                              intervals={"soil_1": 300}),
    )
    assert result["connectivity_status"] == expected


def test_fresh_node_can_have_one_or_all_measurements_stale():
    applied = config(
        devices={"soil_1": {"type": "analog_soil"}, "light_1": {"type": "bh1750"}},
        intervals={"soil_1": 300, "light_1": 60},
    )
    one_stale = calculate(applied_config=applied, readings={"soil_1": NOW, "light_1": ago(241)})
    all_stale = calculate(applied_config=applied, readings={"soil_1": ago(721), "light_1": ago(241)})

    assert one_stale["connectivity_status"] == "online"
    assert one_stale["measurement_states"] == {"soil_1": "ok", "light_1": "stale"}
    assert all_stale["connectivity_status"] == "online"
    assert all_stale["measurement_states"] == {"soil_1": "stale", "light_1": "stale"}


def test_camera_only_node_uses_snapshot_interval():
    result = calculate(applied_config=config(camera={"snapshot_interval": 900}))
    assert result["node_threshold_seconds"] == 1920
    assert result["connectivity_status"] == "online"
    assert result["measurement_states"] == {}


def test_node_without_any_cadence_is_unknown():
    result = calculate(applied_config=config())
    assert result["node_threshold_seconds"] is None
    assert result["connectivity_status"] == "unknown"


def test_wired_and_battery_use_12_and_22_minute_thresholds():
    applied = config(devices={"soil_1": {"type": "analog_soil"}}, intervals={"soil_1": 300})
    wired = calculate(applied_config=applied)
    battery = calculate(applied_config={**applied, "power_policy": "battery"})

    assert wired["node_threshold_seconds"] == 12 * 60
    assert battery["node_threshold_seconds"] == 22 * 60


def test_calibration_exempts_every_output_of_target_device_only():
    applied = config(
        devices={"air_1": {"type": "bme280"}, "soil_1": {"type": "analog_soil"}},
        intervals={"air_1": 60, "soil_1": 60},
    )
    result = calculate(applied_config=applied, calibrating={"air_1"})
    assert result["measurement_states"] == {
        "air_temp_1": "unknown",
        "humidity_1": "unknown",
        "pressure_1": "unknown",
        "soil_1": "stale",
    }


@pytest.mark.parametrize(
    ("last_seen_age", "expected_connectivity"),
    [(0, "online"), (721, "stale"), (2160, "offline")],
)
def test_safe_mode_exempts_measurements_but_not_node_liveness(last_seen_age, expected_connectivity):
    result = calculate(
        node_state={"last_seen_at": ago(last_seen_age), "runtime_mode": "safe_mode"},
        applied_config=config(devices={"soil_1": {"type": "analog_soil"}},
                              intervals={"soil_1": 60}),
    )
    assert result["node_threshold_seconds"] == 720
    assert result["connectivity_status"] == expected_connectivity
    assert result["measurement_states"] == {"soil_1": "unknown"}


def test_multi_output_measurements_share_one_interval():
    result = calculate(
        applied_config=config(devices={"air_1": {"type": "bme280"}}, intervals={"air_1": 60}),
        readings={"air_temp_1": ago(241), "humidity_1": ago(241), "pressure_1": ago(241)},
    )
    assert set(result["measurement_thresholds_seconds"].values()) == {240}
    assert result["measurement_states"] == {
        "air_temp_1": "stale", "humidity_1": "stale", "pressure_1": "stale"
    }


def test_latest_input_error_then_good_reading_wins():
    applied = config(devices={"soil_1": {"type": "analog_soil"}}, intervals={"soil_1": 60})
    failed = calculate(applied_config=applied, readings={"soil_1": ago(20)}, errors={"soil_1": ago(10)})
    recovered = calculate(applied_config=applied, readings={"soil_1": ago(5)}, errors={"soil_1": ago(10)})
    assert failed["measurement_states"]["soil_1"] == "failed"
    assert recovered["measurement_states"]["soil_1"] == "ok"


def test_missing_intervals_block_makes_measurement_unknown():
    result = calculate(
        applied_config={"power_policy": "wired", "devices": {"soil_1": {"type": "analog_soil"}}},
        errors={"soil_1": ago(1)},
    )
    assert result["connectivity_status"] == "unknown"
    assert result["measurement_states"] == {"soil_1": "failed"}
    assert result["measurement_thresholds_seconds"] == {"soil_1": None}


@pytest.mark.parametrize("policy, window", [("wired", 180), ("battery", 240), ("backup", 240)])
def test_settings_reporting_windows(policy, window):
    # The longest cadence wins. Double the interval on battery, never the grace.
    applied = config(power_policy=policy, camera={"snapshot_interval": 30},
                     devices={"soil": {"type": "analog_soil"}}, intervals={"soil": 15})
    for age, state in [(window, "online"), (window + 1, "stale"),
                       (3 * window - 1, "stale"), (3 * window, "offline")]:
        result = calculate(applied_config=applied, node_state={"last_seen_at": ago(age)})
        assert result["node_threshold_seconds"] == window
        assert result["connectivity_status"] == state

    safe = calculate(applied_config=applied,
                     node_state={"runtime_mode": "safe_mode", "last_seen_at": ago(721)})
    assert safe["node_threshold_seconds"] == 720
    assert safe["connectivity_status"] == "stale"

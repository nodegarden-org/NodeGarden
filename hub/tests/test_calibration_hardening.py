"""Two-point calibration coefficient validation.

The fit is only meaningful when the sensor signal actually moved between the
two reference points. These tests pin the rejection behaviour so a degenerate
capture can never produce coefficients — and never leaks a division-by-zero.
"""

import pytest

from nodegarden.calibration.session import (
    InsufficientSeparationError,
    ReferencePoint,
    SessionManager,
)


NOW_ISO = "2026-08-01T12:00:00Z"


def point(reference_value, raw, stddev=0.0):
    return ReferencePoint(
        reference_value=reference_value,
        raw_adc=int(raw),
        stable_mean=float(raw),
        stable_stddev=float(stddev),
        confirmed_at=NOW_ISO,
    )


def test_normal_two_point_fit():
    slope, offset = SessionManager.calculate_coefficients(
        point(4.01, 1200.0), point(7.01, 2000.0)
    )

    assert slope == pytest.approx(0.00375, abs=1e-6)
    assert offset == pytest.approx(-0.49, abs=1e-3)
    # The fit reproduces both reference values.
    assert 1200.0 * slope + offset == pytest.approx(4.01, abs=1e-3)
    assert 2000.0 * slope + offset == pytest.approx(7.01, abs=1e-3)


def test_identical_raw_readings_are_rejected_without_dividing_by_zero():
    with pytest.raises(InsufficientSeparationError) as exc:
        SessionManager.calculate_coefficients(
            point(4.01, 1800.0), point(7.01, 1800.0)
        )

    assert "did not change enough" in str(exc.value)
    assert exc.value.observed_separation == 0.0


def test_separation_smaller_than_the_captured_noise_is_rejected():
    # Two "stable" windows 3 counts apart, each with 4 counts of noise: the
    # points are not distinguishable from one another.
    with pytest.raises(InsufficientSeparationError):
        SessionManager.calculate_coefficients(
            point(4.01, 1800.0, stddev=4.0), point(7.01, 1803.0, stddev=4.0)
        )


def test_a_one_count_move_on_perfectly_flat_windows_is_accepted():
    slope, _ = SessionManager.calculate_coefficients(
        point(4.01, 1800.0, stddev=0.0), point(7.01, 1801.0, stddev=0.0)
    )
    assert slope != 0


def test_required_separation_never_drops_below_one_count():
    assert SessionManager.required_raw_separation(
        point(4.01, 10.0), point(7.01, 11.0)
    ) == 1.0



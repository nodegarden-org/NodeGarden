"""The frontend must not become a second sensor authority.

The frontend keeps a built-in copy of the interpretation contract because the
calibration and scaling panels render synchronously, before any catalog
request resolves. That copy is a MIGRATION SEAM, and a seam with no test is
just a duplicate: the previous arrangement had the same sensor described in
five places and they disagreed in three of them.

So these tests read the checked-in frontend sources and bind them to the
production catalog — the same discipline as test_board_docs_generated.py,
which reads a markdown file for exactly the same reason. Python asserting on
TypeScript looks odd until you notice the alternative is nothing asserting on
anything.

What is bound here:
  1. the wizard's copy, verbatim, string for string
  2. the EC unit contract, where a drift is a 1000x error
  3. the measurement-first onboarding boundary, so it cannot invent a sensor
"""

import re
from pathlib import Path

import pytest

from nodegarden.recipes.interpretation import (
    EC_CANONICAL_UNIT,
    EC_DISPLAY_UNIT,
    EC_REFERENCE_PRESETS,
    INTERPRETATION_PROFILES,
    PH_REFERENCE_PRESETS,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND = REPO_ROOT / "frontend" / "src"

SENSOR_PROFILES_TS = FRONTEND / "features" / "nodes" / "interpretation" / "sensorProfiles.ts"
RECIPE_PROFILE_TS = FRONTEND / "features" / "nodes" / "interpretation" / "recipeProfile.ts"
EC_UNITS_TS = FRONTEND / "lib" / "ecUnits.ts"
ONBOARDING = FRONTEND / "features" / "onboarding"

pytestmark = pytest.mark.skipif(
    not SENSOR_PROFILES_TS.exists(), reason="frontend sources not present"
)


def read(path):
    return path.read_text(encoding="utf-8")


def copy_strings(profile):
    """Every piece of user-facing copy in one interpretation profile."""
    strings = [
        profile["title"], profile["subtitle"], profile["start_label"],
        profile["apply_label"], profile["lede"], profile["review_copy"],
        profile["result_pending_copy"],
    ]
    strings += profile["preparation"]
    strings += profile["trail_labels"]
    for point in profile["points"]:
        strings += [point["title"], point["instruction"]]
        if point["fixed_value_label"]:
            strings.append(point["fixed_value_label"])
    reference = profile["reference"]
    if reference:
        strings += [reference["label"], reference["helper"],
                    reference["display_unit"], reference["canonical_unit"],
                    reference["input_step"]]
    return strings


# ── 1. Wizard copy ─────────────────────────────────────────────


@pytest.mark.parametrize("device_type", sorted(INTERPRETATION_PROFILES))
def test_frontend_builtin_copy_matches_the_catalog(device_type):
    """Word for word. A wizard that says something the catalog does not is a
    wizard nobody can review, because there is no one place to review."""
    source = read(SENSOR_PROFILES_TS)
    profile = INTERPRETATION_PROFILES[device_type]

    for text in copy_strings(profile):
        assert text in source, (
            f"{device_type}: the frontend built-in no longer carries this "
            f"catalog copy — regenerate it from "
            f"hub/nodegarden/recipes/interpretation.py:\n  {text!r}"
        )


@pytest.mark.parametrize("device_type", sorted(INTERPRETATION_PROFILES))
def test_frontend_builtin_declares_the_same_interpretation_kind(device_type):
    source = read(SENSOR_PROFILES_TS)
    profile = INTERPRETATION_PROFILES[device_type]
    block = re.search(
        rf'device_type: "{device_type}",\s*\n\s*kind: "([a-z]+)"', source
    )
    assert block, f"no built-in payload found for {device_type}"
    assert block.group(1) == profile["kind"]


def test_frontend_builtins_cover_exactly_the_catalog_profiles():
    """A built-in for a device type the catalog does not know is copy with no
    author; a missing one renders an empty panel."""
    source = read(SENSOR_PROFILES_TS)
    declared = set(re.findall(r'device_type: "([a-z0-9_]+)",', source))
    assert declared == set(INTERPRETATION_PROFILES)


def test_soil_anchors_are_fixed_in_the_frontend_too():
    source = read(SENSOR_PROFILES_TS)
    assert 'fixed_value: 0,' in source
    assert 'fixed_value: 100,' in source
    assert 'anchor_key: "dry"' in source
    assert 'anchor_key: "wet"' in source


# ── 2. EC unit contract ────────────────────────────────────────


def test_ec_units_agree_across_the_stack():
    """µS/cm canonical, mS/cm display, both sides. A frontend that stored
    1.413 where the hub expects 1413 is a 1000x calibration error that looks
    entirely plausible on screen."""
    units = read(EC_UNITS_TS)
    assert f'EC_CANONICAL_UNIT = "{EC_CANONICAL_UNIT}"' in units
    assert f'EC_DISPLAY_UNIT = "{EC_DISPLAY_UNIT}"' in units


def test_reference_presets_agree_across_the_stack():
    units = read(EC_UNITS_TS)
    ec_presets = re.search(
        r"EC_REFERENCE_PRESETS_CANONICAL = \[([\d,\s]+)\]", units)
    assert ec_presets, "EC canonical presets not found in ecUnits.ts"
    assert [int(v) for v in ec_presets.group(1).replace(" ", "").split(",")] == \
        list(EC_REFERENCE_PRESETS)

    ph_presets = re.search(r"PH_REFERENCE_PRESETS = \[([\d.,\s]+)\]", units)
    assert ph_presets, "pH presets not found in ecUnits.ts"
    assert [float(v) for v in ph_presets.group(1).replace(" ", "").split(",")] == \
        list(PH_REFERENCE_PRESETS)


def test_the_adapter_refuses_an_unknown_unit_pair():
    """No identity fallback. Passing an unconverted mS/cm number through as
    µS/cm is exactly the regression the analog truth pass closed."""
    adapter = read(RECIPE_PROFILE_TS)
    assert "CONVERSIONS[" in adapter
    assert "?? null" in adapter, (
        "the unit conversion lookup gained a default — an unknown unit pair "
        "must resolve to nothing, never to identity"
    )


def test_no_calibration_source_question_reached_the_frontend():
    """One control. NodeGarden does not need to know whether 1.413 came off a
    bottle or a handheld meter."""
    source = read(SENSOR_PROFILES_TS)
    assert not re.search(
        r"handheld meter vs|calibration source|source of (the )?reference",
        source, re.IGNORECASE,
    )


# ── 3. Measurement-first onboarding authority boundary ──────────────


def test_onboarding_offers_no_device_type_the_catalog_does_not_know():
    """The new path consumes recipe objects; it owns no device-type catalog."""
    sources = "\n".join(read(path) for path in ONBOARDING.rglob("*.ts*"))
    assert not re.search(r'device_type\s*:\s*["\'][a-z0-9_]+["\']', sources)
    for legacy_table in (
        "DEVICE_LABELS", "DEVICE_DESCRIPTIONS", "TYPE_BASENAME",
    ):
        assert legacy_table not in sources


def test_driver_backed_i2c_matches_the_catalog_i2c_recipes():
    """Interface membership is recipe/planner truth, not an onboarding list."""
    sources = "\n".join(read(path) for path in ONBOARDING.rglob("*.ts*"))
    assert "DRIVER_BACKED_I2C" not in sources
    assert not re.search(r'interface\s*===?\s*["\']i2c["\']', sources)

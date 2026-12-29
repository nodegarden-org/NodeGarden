"""SensorRecipe canonical truth — model, catalog, cross-layer bindings, API.

These tests read the PRODUCTION catalog and the PRODUCTION API. They restate a
hardware fact only where the fact itself is what is under test (an I2C address,
a resistor value, a canonical unit), because a test carrying its own copy of
the catalog is how this repository ended up with the same sensor described in
five disagreeing places.

The cross-layer section is the part that earns its keep long-term: it binds
recipes to the runtime taxonomy, the interpretation state model, the firmware's
driver dispatch and the frontend's copy, so a recipe cannot claim support the
rest of the system does not actually provide.
"""

import re
from pathlib import Path

import pytest
from fastapi import FastAPI

from nodegarden.analog.interpretation import CALIBRATED_TYPES, SCALED_TYPES
from nodegarden.onboarding.config_validator import DEVICE_OUTPUTS, KNOWN_TYPES
from nodegarden.recipes import interpretation as recipe_interpretation
from nodegarden.recipes.api import router as recipes_router
from nodegarden.recipes.catalog import (
    CONDUCTIVITY_EXCITATION,
    SENSOR_RECIPES,
    recipe_by_id,
    recipes_for_device_type,
    recipes_for_measurement,
    standard_recipes,
)
from nodegarden.recipes.measurements import (
    MEASUREMENT_KEYS,
    MEASUREMENTS,
)
from nodegarden.recipes.model import (
    ADC_INPUT,
    AUTO_DETECTED,
    BIND_MODULE_LOCAL,
    BIND_NOT_CONNECTED,
    BINDING_RESOURCE,
    BLOCKED,
    CONFIG_DEFAULT_PARAM_KEYS,
    DETECTED_ONLY,
    DIGITAL_INPUT,
    EXCLUSIVE,
    I2C_BUS,
    IDENTIFIED,
    ONEWIRE_BUS,
    PART_ENDPOINT_KINDS,
    PART_NET,
    PART_TERMINAL,
    RESOURCE_PARAM_KEYS,
    TERMINAL_BINDINGS,
    UNWIRED_BINDINGS,
    PENDING_REFERENCE_QUALIFICATION,
    PRO,
    QUALIFIED,
    RAIL_3V3,
    RUNTIME_BACKED_LEVELS,
    SHARED,
    STANDARD,
    SUPPLY,
    UNDETECTABLE,
    VERIFIED_REFERENCE,
    VISUAL_MATCH,
    physical_contract_complete,
    provided_measurements,
    required_external_parts,
    standard_conflict,
    validate,
)
from nodegarden.recipes.provenance import (
    is_standard_eligible_method,
    requires_hub_evidence,
)
from test_journal_api import ASGITestClient

REPO_ROOT = Path(__file__).resolve().parents[2]

ALL_IDS = [entry["recipe_id"] for entry in SENSOR_RECIPES]


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(recipes_router)
    with ASGITestClient(app) as c:
        yield c


def resources(recipe, kind):
    return [r for r in recipe["resource_requirements"] if r["kind"] == kind]


def usage_codes(recipe):
    return {entry["code"] for entry in recipe["usage_constraints"]}


def terminal_labels(recipe):
    """Every label a user could read off the module, printed or alternate."""
    labels = set()
    for entry in recipe["terminals"]:
        labels.add(entry["label"])
        labels.update(entry["alt_labels"])
    return labels


# ═══════════════════════════════════════════════════════════════
# 1. Model shape
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize("recipe_id", ALL_IDS)
def test_every_recipe_is_structurally_valid(recipe_id):
    assert validate(recipe_by_id(recipe_id)) == []


def test_recipe_identity_is_unique():
    """recipe_id + recipe_version is what a persisted WiringPlan will carry."""
    identities = [(r["recipe_id"], r["recipe_version"]) for r in SENSOR_RECIPES]
    assert len(identities) == len(set(identities))
    assert len(ALL_IDS) == len(set(ALL_IDS))


@pytest.mark.parametrize("recipe_id", ALL_IDS)
def test_every_recipe_names_a_compatibility_class_not_a_product(recipe_id):
    """A recipe_id that is a SKU means the catalog grew per-seller entries."""
    recipe = recipe_by_id(recipe_id)
    assert recipe["compatibility_class_name"]
    # The reference product may be DFRobot's; the class may not be named for it.
    for ref in recipe["reference_hardware"]:
        assert ref["manufacturer"].lower() not in recipe["recipe_id"].lower(), (
            f"{recipe_id} is named after a manufacturer — a recipe is a "
            f"compatibility class, and clones belong to it too"
        )


@pytest.mark.parametrize("recipe_id", ALL_IDS)
def test_reference_hardware_is_evidence_not_a_shopping_link(recipe_id):
    for ref in recipe_by_id(recipe_id)["reference_hardware"]:
        assert ref["role"] in ("verified_reference", "documented_example")
        assert set(ref) == {"manufacturer", "model", "role", "note"}, (
            "reference hardware gained a field — prices and purchase links "
            "turn a compatibility class into a listing recommendation"
        )


def test_standard_recipes_have_a_complete_physical_contract():
    for recipe in standard_recipes():
        assert physical_contract_complete(recipe), recipe["recipe_id"]


def test_standard_recipes_are_qualified_hardware():
    """STANDARD means NodeGarden recommends it. Recommending unqualified
    hardware is the exact claim this catalog exists not to make."""
    for recipe in standard_recipes():
        assert recipe["qualification"] == QUALIFIED, recipe["recipe_id"]


# ═══════════════════════════════════════════════════════════════
# 2. Measurement vocabulary and mapping
# ═══════════════════════════════════════════════════════════════


def test_the_nine_alpha_measurements_exist():
    assert set(MEASUREMENT_KEYS) == {
        "air_temperature", "humidity", "water_temperature", "ph", "ec",
        "light", "air_pressure", "water_level_switch", "soil_moisture",
    }


def test_measurement_tiers_match_the_frozen_product_model():
    tiers = {entry["measurement"]: entry["tier"] for entry in MEASUREMENTS}
    assert tiers["air_temperature"] == "primary"
    assert tiers["humidity"] == "primary"
    assert tiers["water_temperature"] == "primary"
    assert tiers["ph"] == "primary"
    assert tiers["ec"] == "primary"
    assert tiers["light"] == "primary"
    assert tiers["air_pressure"] == "show_more"
    assert tiers["water_level_switch"] == "show_more"
    assert tiers["soil_moisture"] == "show_more"


def test_low_water_switch_is_action_worded_and_not_continuous_level():
    entry = next(e for e in MEASUREMENTS if e["measurement"] == "water_level_switch")
    assert entry["label"] == "Low-water switch"
    assert "not a continuous" in entry["note"]


@pytest.mark.parametrize("measurement", MEASUREMENT_KEYS)
def test_every_measurement_has_at_least_one_recipe(measurement):
    assert recipes_for_measurement(measurement)


@pytest.mark.parametrize("measurement", MEASUREMENT_KEYS)
def test_every_measurement_has_a_standard_or_detected_path(measurement):
    """A measurement offered with only a PRO slot behind it is an offer
    NodeGarden cannot honour in Standard Mode."""
    levels = {r["support_level"] for r in recipes_for_measurement(measurement)}
    assert levels & {STANDARD, DETECTED_ONLY}, measurement


def test_ec_offers_two_standard_classes_and_one_unqualified_slot():
    """EC is the one Alpha measurement where hardware choice is unavoidable."""
    options = recipes_for_measurement("ec")
    by_level = {r["recipe_id"]: r["support_level"] for r in options}
    assert by_level == {
        "ec_budget_tds_analog_compatible": STANDARD,
        "ec_bnc_k1_analog_compatible": STANDARD,
        "ec_industrial_continuous_unqualified": PRO,
    }


def test_ph_has_exactly_one_standard_class_so_no_question_is_forced():
    standard = [r for r in recipes_for_measurement("ph")
                if r["support_level"] == STANDARD]
    assert len(standard) == 1


def test_air_temperature_maps_to_both_bosch_recipes():
    by_level = {r["recipe_id"]: r["support_level"]
                for r in recipes_for_measurement("air_temperature")}
    assert by_level == {
        "air_bme280_compatible": STANDARD,
        "air_bmp280_detected": DETECTED_ONLY,
    }


# ═══════════════════════════════════════════════════════════════
# 3. Multi-output semantics
# ═══════════════════════════════════════════════════════════════


def test_bme280_is_one_recipe_providing_three_measurements():
    """Three separate BME280 recipes would let a plan allocate one chip twice."""
    recipe = recipe_by_id("air_bme280_compatible")
    assert provided_measurements(recipe) == [
        "air_temperature", "humidity", "air_pressure",
    ]
    assert len(recipes_for_device_type("bme280")) == 1


def test_no_recipe_is_a_single_output_slice_of_a_multi_output_device():
    """The failure mode: air_bme280_temperature / _humidity / _pressure."""
    for device_type, outputs in DEVICE_OUTPUTS.items():
        if len(outputs) < 2:
            continue
        for recipe in recipes_for_device_type(device_type):
            assert len(recipe["provides"]) == len(outputs), (
                f"{recipe['recipe_id']} claims {len(recipe['provides'])} of "
                f"{device_type}'s {len(outputs)} outputs — a multi-output "
                f"device is provisioned whole"
            )


@pytest.mark.parametrize("recipe_id", ALL_IDS)
def test_provides_binds_to_real_runtime_outputs(recipe_id):
    """Each provided measurement names an output the device actually emits."""
    recipe = recipe_by_id(recipe_id)
    outputs = DEVICE_OUTPUTS.get(recipe["device_type"])
    if outputs is None:
        pytest.skip(f"{recipe['device_type']} has no runtime outputs")
    available = {output.id_prefix for output in outputs}
    claimed = {entry["output"] for entry in recipe["provides"]}
    assert claimed == available, (
        f"{recipe_id} claims outputs {claimed}, {recipe['device_type']} "
        f"emits {available}"
    )


@pytest.mark.parametrize("recipe_id", ALL_IDS)
def test_provided_measurement_semantics_match_the_runtime_output(recipe_id):
    """`humidity` must not be wired to the output that reports pressure."""
    recipe = recipe_by_id(recipe_id)
    outputs = DEVICE_OUTPUTS.get(recipe["device_type"])
    if outputs is None:
        pytest.skip(f"{recipe['device_type']} has no runtime outputs")
    by_prefix = {output.id_prefix: output for output in outputs}
    vocabulary = {e["measurement"]: e for e in MEASUREMENTS}
    for entry in recipe["provides"]:
        output = by_prefix[entry["output"]]
        expected = vocabulary[entry["measurement"]]["semantic_type"]
        assert output.semantic_type == expected, (
            f"{recipe_id}: {entry['measurement']} expects semantic type "
            f"{expected!r}, output {entry['output']!r} reports "
            f"{output.semantic_type!r}"
        )


def test_bmp280_does_not_pretend_to_have_humidity():
    recipe = recipe_by_id("air_bmp280_detected")
    assert "humidity" not in provided_measurements(recipe)
    assert "no_humidity_output" in usage_codes(recipe)


# ═══════════════════════════════════════════════════════════════
# 4. Support levels and detection
# ═══════════════════════════════════════════════════════════════


def test_bmp280_is_detected_only_and_never_recommended():
    """A driver existing is not a reason to recommend the sensor that does less."""
    assert recipe_by_id("air_bmp280_detected")["support_level"] == DETECTED_ONLY


def test_detected_only_recipes_can_actually_be_detected():
    """DETECTED_ONLY hardware nobody can detect would never be offered at all."""
    for recipe in SENSOR_RECIPES:
        if recipe["support_level"] != DETECTED_ONLY:
            continue
        assert recipe["detection"] == IDENTIFIED, recipe["recipe_id"]
        assert recipe["detection_reported"] is True, recipe["recipe_id"]


def test_detection_capability_is_separate_from_what_discovery_reports():
    """Modelling the possibility as the practice makes a UI wait forever."""
    # Positively identified by chip ID, and actually surfaced today.
    for recipe_id in ("air_bme280_compatible", "air_bmp280_detected"):
        recipe = recipe_by_id(recipe_id)
        assert recipe["detection"] == IDENTIFIED
        assert recipe["detection_reported"] is True

    # BH1750 ACKs on the bus, but the firmware scan only chip-IDs the Bosch
    # addresses and drops every other ACK — so it is never reported.
    bh1750 = recipe_by_id("light_bh1750_compatible")
    assert bh1750["detection"] == "bus_presence"
    assert bh1750["detection_reported"] is False

    # OneWire enumeration is possible; the reported array is hardcoded empty.
    ds18b20 = recipe_by_id("water_temp_ds18b20_3wire")
    assert ds18b20["detection"] == "bus_presence"
    assert ds18b20["detection_reported"] is False

    # Analog carries no identity — this one is physics, not a missing feature.
    for recipe_id in ("ph_gravity_v2_compatible",
                      "ec_budget_tds_analog_compatible",
                      "ec_bnc_k1_analog_compatible",
                      "soil_capacitive_v12_compatible",
                      "level_float_switch_2wire"):
        assert recipe_by_id(recipe_id)["detection"] == UNDETECTABLE


def test_undetectable_hardware_never_offers_an_auto_detect_path():
    for recipe in SENSOR_RECIPES:
        if recipe["detection"] == UNDETECTABLE:
            assert AUTO_DETECTED not in recipe["match_methods"], recipe["recipe_id"]


# ═══════════════════════════════════════════════════════════════
# 5. Per-recipe hardware contracts
# ═══════════════════════════════════════════════════════════════


def test_bme280_contract():
    recipe = recipe_by_id("air_bme280_compatible")
    assert recipe["support_level"] == STANDARD
    assert recipe["device_type"] == "bme280"
    assert recipe["interface"] == "i2c"
    assert recipe["supply_rail"] == RAIL_3V3
    assert recipe["i2c_addresses"] == ["0x76", "0x77"]
    # The bus is shared: a second I2C sensor costs zero extra pins.
    assert resources(recipe, I2C_BUS)[0]["sharing"] == SHARED
    assert {"VCC", "GND", "SCL", "SDA"} <= terminal_labels(recipe)
    # SDO/CSB are visible on the module and stay unconnected in Standard Mode.
    optional = {t["label"] for t in recipe["terminals"] if not t["required"]}
    assert {"SDO", "CSB"} <= optional
    assert recipe["interpretation"]["kind"] == "ready"


def test_ds18b20_contract():
    recipe = recipe_by_id("water_temp_ds18b20_3wire")
    assert recipe["support_level"] == STANDARD
    assert recipe["interface"] == "onewire"
    assert recipe["supply_rail"] == RAIL_3V3
    assert {"VDD", "GND", "DQ"} <= terminal_labels(recipe)
    assert "DATA" in terminal_labels(recipe)

    # The pull-up is a REQUIRED PART, not advice. The firmware opens a bare
    # OneWire and does not substitute an internal pull-up for it.
    parts = required_external_parts(recipe)
    assert len(parts) == 1
    assert "4.7" in parts[0]["description"]
    assert "3V3" in parts[0]["placement"]

    # Alpha OneWire policy: three-wire, no parasite power, one probe per pin.
    assert {"three_wire_only", "one_probe_per_pin"} <= usage_codes(recipe)
    assert resources(recipe, ONEWIRE_BUS)[0]["sharing"] == EXCLUSIVE


def test_ph_contract():
    recipe = recipe_by_id("ph_gravity_v2_compatible")
    assert recipe["support_level"] == STANDARD
    assert recipe["device_type"] == "analog_ph"
    assert recipe["supply_rail"] == RAIL_3V3
    assert resources(recipe, ADC_INPUT)
    assert recipe["interpretation"]["kind"] == "calibration"

    # The recipe describes a CHAIN: electrode -> interface board -> node.
    assert "BNC" in terminal_labels(recipe)
    assert {"-", "+", "A"} <= terminal_labels(recipe)
    hints = recipe["identification"]
    assert "BNC socket" in hints["connectors"]
    assert "- + A" in hints["terminal_patterns"]

    # Verified against a real interface board, without claiming a user's board
    # IS that product.
    refs = recipe["reference_hardware"]
    assert any(r["manufacturer"] == "DFRobot" and r["role"] == VERIFIED_REFERENCE
               for r in refs)

    # Lab vs industrial probe is a usage constraint, not a second recipe.
    assert "long_term_immersion_recommendation" in usage_codes(recipe)
    assert len([r for r in recipes_for_device_type("analog_ph")]) == 1


def test_budget_ec_contract():
    """The hobby EC path. Every assertion here is a thing that must NOT happen."""
    recipe = recipe_by_id("ec_budget_tds_analog_compatible")
    assert recipe["support_level"] == STANDARD
    # Reuses the existing runtime type — no new driver, no TDS device type.
    assert recipe["device_type"] == "analog_ec"
    assert recipe["supply_rail"] == RAIL_3V3
    assert resources(recipe, ADC_INPUT)

    # Direct raw -> EC calibration. No ppm intermediate, no vendor factor.
    assert recipe["interpretation"]["kind"] == "calibration"
    assert recipe["interpretation"]["reference"]["canonical_unit"] == "µS/cm"

    # No range is frozen: no concrete budget board has been qualified in-repo,
    # and a plausible-looking span would be invented numbers.
    assert recipe["measurement_range"] is None
    assert recipe["range_qualification"] == PENDING_REFERENCE_QUALIFICATION
    assert recipe["reference_hardware"] == []

    assert {"budget_grade", "estimated_uncompensated",
            "continuous_monitoring_intent"} <= usage_codes(recipe)


def test_no_tds_conversion_exists_anywhere_in_the_catalog():
    """raw -> TDS ppm -> conversion factor -> EC is the chain NOT taken.

    Checked on the DATA rather than on the prose: the modules are allowed to
    explain at length why the vendor chain is rejected, and a keyword ban on
    the source text would forbid the explanation along with the mistake.
    """
    from nodegarden.recipes import catalog, interpretation

    # A conversion factor could only live in code as an identifier. The 0.5 /
    # 0.64 / 0.7 constants vary by vendor and by solution, which is what makes
    # multiplying by one of them an invented number rather than a measurement.
    for module in (catalog, interpretation):
        source = Path(module.__file__).read_text(encoding="utf-8")
        for banned in ("tds_factor", "conversion_factor", "ppm_factor",
                       "TDS_FACTOR", "tds_to_ec"):
            assert banned not in source, f"{module.__name__}: {banned}"

    for recipe in recipes_for_device_type("analog_ec"):
        # The measurement is EC and its unit is conductivity's, at every layer.
        assert provided_measurements(recipe) == ["ec"]
        reference = recipe["interpretation"].get("reference")
        if reference:
            assert reference["canonical_unit"] == "µS/cm"
            assert "ppm" not in reference["display_unit"]
            assert "ppm" not in reference["label"].lower()
        # Nothing in the recipe declares an intermediate quantity to convert
        # from — the calibration maps raw ADC straight to EC.
        assert "tds" not in str(recipe["interpretation"]).lower()


def test_bnc_k1_ec_contract():
    recipe = recipe_by_id("ec_bnc_k1_analog_compatible")
    assert recipe["support_level"] == STANDARD
    assert recipe["device_type"] == "analog_ec"
    assert recipe["supply_rail"] == RAIL_3V3
    assert recipe["interpretation"]["kind"] == "calibration"
    assert "long_term_immersion_not_recommended" in usage_codes(recipe)
    # Not presented as the permanent-immersion answer.
    assert "long_term_immersion_recommendation" not in usage_codes(recipe)


def test_industrial_ec_is_not_falsely_qualified():
    recipe = recipe_by_id("ec_industrial_continuous_unqualified")
    assert recipe["support_level"] == PRO
    assert recipe["qualification"] == PENDING_REFERENCE_QUALIFICATION
    assert recipe["reference_hardware"] == []
    # No invented physical contract: plausible terminals would make an
    # unqualified slot look plannable.
    assert recipe["terminals"] == []
    assert recipe["resource_requirements"] == []
    assert recipe["supply_rail"] is None
    assert "pending_hardware_qualification" in usage_codes(recipe)


def test_bh1750_contract():
    recipe = recipe_by_id("light_bh1750_compatible")
    assert recipe["support_level"] == STANDARD
    assert recipe["interface"] == "i2c"
    assert recipe["supply_rail"] == RAIL_3V3
    assert recipe["i2c_addresses"] == ["0x23", "0x5C"]
    assert {"VCC", "GND", "SCL", "SDA", "ADDR"} <= terminal_labels(recipe)
    addr = next(t for t in recipe["terminals"] if t["label"] == "ADDR")
    assert addr["required"] is False
    assert recipe["interpretation"]["kind"] == "ready"


def test_soil_contract():
    recipe = recipe_by_id("soil_capacitive_v12_compatible")
    assert recipe["support_level"] == STANDARD
    assert recipe["device_type"] == "analog_soil"
    assert recipe["supply_rail"] == RAIL_3V3
    assert resources(recipe, ADC_INPUT)
    assert recipe["interpretation"]["kind"] == "scaling"
    # Dry/wet raw counts vary per board, rail and soil — which is exactly why
    # the user captures them instead of inheriting someone else's numbers.
    assert recipe["measurement_range"] is None
    assert {"electronics_must_remain_dry", "capacitive_only"} <= usage_codes(recipe)
    assert "capacitive" in recipe["compatibility_class_name"].lower()


def test_float_switch_contract():
    recipe = recipe_by_id("level_float_switch_2wire")
    assert recipe["support_level"] == STANDARD
    assert recipe["device_type"] == "float_switch"
    assert recipe["interface"] == "digital"
    # Passive contact: no supply rail, and none required.
    assert recipe["supply_rail"] is None
    assert resources(recipe, SUPPLY) == []

    # The resource requirement constrains WHICH pin the planner may pick; the
    # config default is what the firmware is told. They were one dict, and the
    # planner pass split them: `inverted: false` is no more possible on one
    # board than another and must never participate in pin selection.
    digital = resources(recipe, DIGITAL_INPUT)[0]
    assert digital["params"] == {"requires_internal_pull_up": True}
    assert "pull-up" in digital["note"]
    assert recipe["config_defaults"] == {"params": {"pull": "up",
                                                    "inverted": False}}

    assert recipe["interpretation"]["kind"] == "ready"
    assert "guided_mounting_orientation" in usage_codes(recipe)
    assert "switch_not_continuous_level" in usage_codes(recipe)
    # Device label may be neutral; the measurement is action-worded.
    assert recipe["display_name"] == "Water level switch"
    assert recipe["beginner_label"] == "Low-water switch"


# ═══════════════════════════════════════════════════════════════
# 6. Supply policy
# ═══════════════════════════════════════════════════════════════


def test_every_powered_standard_recipe_uses_3v3():
    for recipe in standard_recipes():
        if recipe["supply_rail"] is None:
            # Only a passive device may decline to name a rail.
            assert resources(recipe, SUPPLY) == [], recipe["recipe_id"]
            continue
        assert recipe["supply_rail"] == RAIL_3V3, recipe["recipe_id"]
        for entry in resources(recipe, SUPPLY):
            assert entry["rail"] == RAIL_3V3, recipe["recipe_id"]


def test_the_model_does_not_forbid_a_future_5v_recipe():
    """3V3 is a fact about these recipes, not a law of NodeGarden."""
    from nodegarden.recipes.model import RAIL_5V, resource

    entry = resource(SUPPLY, sharing=SHARED, rail=RAIL_5V)
    assert entry["rail"] == RAIL_5V


# ═══════════════════════════════════════════════════════════════
# 7. Usage vs compatibility constraints
# ═══════════════════════════════════════════════════════════════


def test_usage_constraints_are_structured_not_free_text_warnings():
    for recipe in SENSOR_RECIPES:
        assert "warnings" not in recipe, recipe["recipe_id"]
        for entry in recipe["usage_constraints"]:
            assert set(entry) == {"code", "note"}
            assert re.fullmatch(r"[a-z0-9_]+", entry["code"]), entry


def test_ph_and_conductivity_are_structurally_incompatible_in_standard():
    ph = recipe_by_id("ph_gravity_v2_compatible")
    for ec_id in ("ec_budget_tds_analog_compatible",
                  "ec_bnc_k1_analog_compatible",
                  "ec_industrial_continuous_unqualified"):
        ec = recipe_by_id(ec_id)
        conflict = standard_conflict(ph, ec)
        assert conflict is not None, ec_id
        assert conflict["standard_policy"] == BLOCKED
        assert conflict["reason_code"] == "shared_water_interference"


def test_the_conflict_is_found_in_both_directions():
    """Only pH declares it. An answer that depended on iteration order would
    be a planner bug waiting to happen."""
    ph = recipe_by_id("ph_gravity_v2_compatible")
    ec = recipe_by_id("ec_budget_tds_analog_compatible")
    forward = standard_conflict(ph, ec)
    backward = standard_conflict(ec, ph)
    assert forward is not None and backward is not None
    assert forward["reason_code"] == backward["reason_code"]
    assert forward["declared_by"] == backward["declared_by"] == ph["recipe_id"]


def test_every_conductivity_recipe_carries_the_excitation_tag():
    """A new EC recipe inherits the pH conflict by carrying the tag — it does
    not have to be listed by name anywhere."""
    for recipe in recipes_for_device_type("analog_ec"):
        assert CONDUCTIVITY_EXCITATION in recipe["compatibility_tags"], (
            recipe["recipe_id"]
        )


def test_non_conflicting_recipes_do_not_conflict():
    ph = recipe_by_id("ph_gravity_v2_compatible")
    for other_id in ("air_bme280_compatible", "water_temp_ds18b20_3wire",
                     "light_bh1750_compatible", "level_float_switch_2wire"):
        assert standard_conflict(ph, recipe_by_id(other_id)) is None, other_id


# ═══════════════════════════════════════════════════════════════
# 8. Cross-layer consistency — the anti-drift section
# ═══════════════════════════════════════════════════════════════


def test_runtime_backed_recipes_use_known_device_types():
    """A STANDARD recipe on a type the hub does not know is unpushable."""
    for recipe in SENSOR_RECIPES:
        if recipe["support_level"] in RUNTIME_BACKED_LEVELS:
            assert recipe["device_type"] in KNOWN_TYPES, recipe["recipe_id"]


def test_runtime_backed_recipes_use_firmware_supported_device_types():
    """Bound to the firmware's actual driver dispatch, not to a list of
    types someone believed the firmware had."""
    scheduler = (REPO_ROOT / "firmware" / "src" / "runtime" / "scheduler.cpp"
                 ).read_text(encoding="utf-8")
    dispatched = set(re.findall(r'type == "([a-z0-9_]+)"', scheduler))
    assert dispatched, "could not read the firmware driver dispatch"

    for recipe in SENSOR_RECIPES:
        if recipe["support_level"] in RUNTIME_BACKED_LEVELS:
            assert recipe["device_type"] in dispatched, (
                f"{recipe['recipe_id']} is {recipe['support_level']} but the "
                f"firmware has no driver for {recipe['device_type']}"
            )


def test_every_recipe_device_type_has_runtime_outputs():
    for recipe in SENSOR_RECIPES:
        if recipe["support_level"] in RUNTIME_BACKED_LEVELS:
            assert recipe["device_type"] in DEVICE_OUTPUTS, recipe["recipe_id"]


def test_measurement_semantic_types_exist_in_the_output_taxonomy():
    """A measurement no runtime output can produce is one NodeGarden cannot
    actually deliver."""
    produced = {
        output.semantic_type
        for outputs in DEVICE_OUTPUTS.values()
        for output in outputs
    }
    for entry in MEASUREMENTS:
        assert entry["semantic_type"] in produced, entry["measurement"]


def test_measurement_units_match_the_runtime_output_units():
    """The EC unit contract, checked where it would actually break: µS/cm in
    the vocabulary and µS/cm in the output taxonomy."""
    vocabulary = {e["measurement"]: e for e in MEASUREMENTS}
    for recipe in SENSOR_RECIPES:
        outputs = DEVICE_OUTPUTS.get(recipe["device_type"])
        if outputs is None:
            continue
        by_prefix = {output.id_prefix: output for output in outputs}
        for entry in recipe["provides"]:
            expected = vocabulary[entry["measurement"]]["canonical_unit"]
            if expected is None:
                continue
            assert by_prefix[entry["output"]].unit == expected, (
                f"{recipe['recipe_id']}: {entry['measurement']} is "
                f"{expected}, runtime output says "
                f"{by_prefix[entry['output']].unit}"
            )


def test_calibration_recipes_map_to_calibratable_runtime_types():
    for recipe in SENSOR_RECIPES:
        if recipe["interpretation"]["kind"] == "calibration":
            assert recipe["device_type"] in CALIBRATED_TYPES, recipe["recipe_id"]


def test_scaling_recipes_map_to_scalable_runtime_types():
    for recipe in SENSOR_RECIPES:
        if recipe["interpretation"]["kind"] == "scaling":
            assert recipe["device_type"] in SCALED_TYPES, recipe["recipe_id"]


def test_ready_recipes_need_nothing_from_the_user():
    for recipe in SENSOR_RECIPES:
        if recipe["interpretation"]["kind"] == "ready":
            assert recipe["device_type"] not in CALIBRATED_TYPES
            assert recipe["device_type"] not in SCALED_TYPES


def test_interpretation_kind_agrees_with_the_runtime_state_model():
    """The binding between the product copy and the state machine that will
    actually demand the work."""
    for recipe in SENSOR_RECIPES:
        expected = recipe_interpretation.expected_kind(recipe["device_type"])
        assert recipe["interpretation"]["kind"] == expected, recipe["recipe_id"]


def test_recipes_sharing_a_device_type_share_one_interpretation():
    """Three EC recipes, one calibration story. A node's config records only
    the device type, so per-recipe copy would be unresolvable."""
    for device_type in {r["device_type"] for r in SENSOR_RECIPES}:
        profiles = [r["interpretation"] for r in recipes_for_device_type(device_type)]
        first = profiles[0]
        for other in profiles[1:]:
            assert other == first, device_type


def test_ec_canonical_unit_is_microsiemens_everywhere():
    ec_profile = recipe_interpretation.interpretation_for("analog_ec")
    assert ec_profile["reference"]["canonical_unit"] == "µS/cm"
    assert ec_profile["reference"]["display_unit"] == "mS/cm"
    # Canonical presets. 1.413 reaching storage as 1.413 instead of 1413 is a
    # 1000x error that looks entirely plausible on screen.
    assert ec_profile["reference"]["presets"] == [1413, 2760]


def test_ph_references_are_the_standard_buffers():
    ph_profile = recipe_interpretation.interpretation_for("analog_ph")
    assert ph_profile["reference"]["presets"] == [4.0, 7.0, 10.0]
    assert ph_profile["reference"]["canonical_unit"] == "pH"


def test_soil_anchors_are_fixed_and_never_typed_by_the_user():
    soil = recipe_interpretation.interpretation_for("analog_soil")
    assert soil["reference"] is None
    assert [p["fixed_value"] for p in soil["points"]] == [0, 100]
    assert [p["anchor_key"] for p in soil["points"]] == ["dry", "wet"]


def test_the_wizard_is_never_asked_where_a_number_came_from():
    """One control, no calibration-source decision step."""
    source = Path(recipe_interpretation.__file__).read_text(encoding="utf-8")
    assert not re.search(r"handheld meter vs|calibration source|source of "
                         r"(the )?reference", source, re.IGNORECASE)
    ec_profile = recipe_interpretation.interpretation_for("analog_ec")
    assert "handheld EC meter" in ec_profile["reference"]["helper"]


def test_no_recipe_freezes_an_unqualified_measurement_range():
    for recipe in SENSOR_RECIPES:
        if recipe["measurement_range"] is not None:
            assert recipe["range_qualification"] == QUALIFIED, recipe["recipe_id"]


def test_no_speculative_ec_range_is_encoded():
    """The specific numbers a previous design pass was tempted to invent."""
    source = (Path(__file__).resolve().parents[1] / "nodegarden" / "recipes"
              / "catalog.py").read_text(encoding="utf-8")
    for speculative in ("0.5-2.5", "2.5-3.5", "0.5–2.5", "2.5–3.5"):
        assert speculative not in source


# ═══════════════════════════════════════════════════════════════
# 9. Match provenance
# ═══════════════════════════════════════════════════════════════


def test_all_four_match_methods_are_representable():
    from nodegarden.recipes.provenance import match_provenance

    auto = match_provenance("air_bme280_compatible", 1, "auto_detected",
                            {"kind": "i2c_chip_id", "value": "0x60"})
    assert auto["match_evidence"]["value"] == "0x60"

    exact = match_provenance("ph_gravity_v2_compatible", 1, "exact_reference",
                             {"kind": "reference",
                              "manufacturer": "DFRobot",
                              "model": "Gravity analog pH V2"})
    assert exact["match_method"] == "exact_reference"

    visual = match_provenance("ph_gravity_v2_compatible", 1, "visual_match",
                              {"kind": "visual",
                               "visual_profile": "small_bnc_analog_ph_board",
                               "terminal_pattern": "- + A"})
    assert visual["match_evidence"]["visual_profile"] == "small_bnc_analog_ph_board"

    custom = match_provenance("ec_industrial_continuous_unqualified", 1,
                              "custom", {"kind": "user_declared"})
    assert custom["match_method"] == "custom"


def test_provenance_refuses_a_confidence_score():
    """No number measures this. A percentage would license certainty the
    system does not have."""
    from nodegarden.recipes.provenance import validate_provenance

    problems = validate_provenance({
        "recipe_id": "ph_gravity_v2_compatible",
        "recipe_version": 1,
        "match_method": "visual_match",
        "match_evidence": {"kind": "visual", "confidence": 0.82},
    })
    assert any("confidence" in p for p in problems)


def test_provenance_refuses_transcripts_and_seller_names():
    from nodegarden.recipes.provenance import validate_provenance

    for key, value in (("answers", ["yes", "no"]),
                       ("screenshot", "data:image/png;base64,..."),
                       ("seller", "some-aliexpress-store")):
        problems = validate_provenance({
            "recipe_id": "ph_gravity_v2_compatible",
            "recipe_version": 1,
            "match_method": "visual_match",
            "match_evidence": {"kind": "visual", key: value},
        })
        assert problems, key


def test_evidence_kind_must_fit_the_method():
    from nodegarden.recipes.provenance import validate_provenance

    problems = validate_provenance({
        "recipe_id": "ph_gravity_v2_compatible",
        "recipe_version": 1,
        "match_method": "visual_match",
        "match_evidence": {"kind": "i2c_chip_id", "value": "0x60"},
    })
    assert any("cannot support" in p for p in problems)


def test_visual_match_is_not_recorded_as_verified_identification():
    """The distinction the whole module exists to preserve."""
    from nodegarden.recipes.provenance import (
        is_verified_identification,
        match_provenance,
    )

    visual = match_provenance("ph_gravity_v2_compatible", 1, "visual_match",
                              {"kind": "visual",
                               "visual_profile": "small_bnc_analog_ph_board"})
    auto = match_provenance("air_bme280_compatible", 1, "auto_detected",
                            {"kind": "i2c_chip_id", "value": "0x60"})
    assert is_verified_identification(visual) is False
    assert is_verified_identification(auto) is True


def test_every_recipe_supports_the_i_am_not_sure_path():
    """"Mine looks different" is a normal outcome, not an error state."""
    for recipe in SENSOR_RECIPES:
        assert "custom" in recipe["match_methods"], recipe["recipe_id"]


def test_standard_recipes_carry_identification_hints_for_visual_matching():
    for recipe in standard_recipes():
        hints = recipe["identification"]
        assert hints is not None, recipe["recipe_id"]
        assert hints["visual_profile"], recipe["recipe_id"]
        assert hints["recognition"], recipe["recipe_id"]
        assert VISUAL_MATCH in recipe["match_methods"], recipe["recipe_id"]


# ═══════════════════════════════════════════════════════════════
# 10. API
# ═══════════════════════════════════════════════════════════════


def test_recipe_list_serves_the_production_catalog(client):
    body = client.get("/api/sensor-recipes").json()
    assert [entry["recipe_id"] for entry in body["items"]] == ALL_IDS


def test_recipe_payload_is_the_catalog_record_unreshaped(client):
    """A frontend type written against this response cannot describe a field
    the catalog does not have."""
    body = client.get("/api/sensor-recipes").json()
    for served, canonical in zip(body["items"], SENSOR_RECIPES, strict=True):
        assert set(served) == set(canonical)


def test_recipe_detail(client):
    body = client.get("/api/sensor-recipes/ph_gravity_v2_compatible").json()
    assert body["device_type"] == "analog_ph"
    assert body["recipe_version"] == 1


def test_unknown_recipe_is_404(client):
    assert client.get("/api/sensor-recipes/nope").status_code == 404


def test_measurement_endpoint_answers_the_selection_question(client):
    body = client.get("/api/measurements").json()
    by_key = {entry["measurement"]: entry for entry in body["items"]}
    assert set(by_key) == set(MEASUREMENT_KEYS)

    ec_options = {r["recipe_id"] for r in by_key["ec"]["recipes"]}
    assert ec_options == {
        "ec_budget_tds_analog_compatible",
        "ec_bnc_k1_analog_compatible",
        "ec_industrial_continuous_unqualified",
    }

    humidity = by_key["humidity"]["recipes"]
    assert [r["recipe_id"] for r in humidity] == ["air_bme280_compatible"]
    # A multi-output device brings its other measurements along; the UI has to
    # be able to say so rather than pretend the extras were requested.
    assert set(humidity[0]["also_provides"]) == {"air_temperature", "air_pressure"}
    assert humidity[0]["output"] == "humidity"


def test_measurement_endpoint_names_the_right_output_per_measurement(client):
    body = client.get("/api/measurements").json()
    by_key = {entry["measurement"]: entry for entry in body["items"]}
    bme = {
        key: next(r["output"] for r in by_key[key]["recipes"]
                  if r["recipe_id"] == "air_bme280_compatible")
        for key in ("air_temperature", "humidity", "air_pressure")
    }
    assert bme == {
        "air_temperature": "air_temp",
        "humidity": "humidity",
        "air_pressure": "pressure",
    }


def test_conflicts_endpoint_reports_the_ph_ec_block(client):
    body = client.get(
        "/api/sensor-recipes/ph_gravity_v2_compatible/conflicts").json()
    assert {entry["with_recipe"] for entry in body["items"]} == {
        "ec_budget_tds_analog_compatible",
        "ec_bnc_k1_analog_compatible",
        "ec_industrial_continuous_unqualified",
    }
    assert all(entry["standard_policy"] == BLOCKED for entry in body["items"])
    assert all(entry["reason_code"] == "shared_water_interference"
               for entry in body["items"])


def test_conflicts_endpoint_answers_from_the_ec_side_too(client):
    """Only pH declares the rule; asking an EC recipe must still find it."""
    body = client.get(
        "/api/sensor-recipes/ec_budget_tds_analog_compatible/conflicts").json()
    assert [entry["with_recipe"] for entry in body["items"]] == [
        "ph_gravity_v2_compatible"
    ]
    # Ownership survives the query direction.
    assert body["items"][0]["declared_by"] == "ph_gravity_v2_compatible"


# ═══════════════════════════════════════════════════════════════
# 11. Planner-facing contract
# ═══════════════════════════════════════════════════════════════
#
# Added with the WiringPlanner. These are the facts a planner has to act on
# structurally, and each one replaced something it previously had to infer:
# a terminal's meaning from its printed label, a resistor's position from an
# English sentence, a board requirement from a dict that also held driver
# settings.


@pytest.mark.parametrize("recipe_id", ALL_IDS)
def test_every_terminal_states_what_it_wires_to(recipe_id):
    """A planner that read meaning out of "A", "VCC" or "SDA" would be a second
    hardware authority hiding inside the planner. "A" is an analog output on
    the pH board, a pin name on a FireBeetle, and neither on a BH1750."""
    for entry in recipe_by_id(recipe_id)["terminals"]:
        assert entry["binding"] in TERMINAL_BINDINGS, entry["label"]


@pytest.mark.parametrize("recipe_id", ALL_IDS)
def test_a_wired_terminal_consumes_a_resource_the_recipe_reserved(recipe_id):
    """Otherwise a recipe could bind a terminal to an ADC it never asked the
    planner for, and the plan would name a pin nothing allocated."""
    recipe = recipe_by_id(recipe_id)
    declared = {entry["kind"] for entry in recipe["resource_requirements"]}
    for entry in recipe["terminals"]:
        needed = BINDING_RESOURCE.get(entry["binding"])
        if needed is not None:
            assert needed in declared, f"{recipe_id}.{entry['label']}"


@pytest.mark.parametrize("recipe_id", ALL_IDS)
def test_an_unwired_terminal_says_why(recipe_id):
    """"Leave it alone" and "the electrode goes here" are different
    instructions, and a guide that confused them would tell someone to leave
    the probe off."""
    for entry in recipe_by_id(recipe_id)["terminals"]:
        if entry["binding"] in UNWIRED_BINDINGS:
            assert entry["binding_reason"], entry["label"]
            assert not entry["required"], entry["label"]


def test_the_bosch_and_bh1750_address_pins_are_explicitly_left_alone():
    """The beginner benchmark: the user can see these pads, so an instruction
    that ignores them reads as an instruction that forgot them."""
    for recipe_id, label in (("air_bme280_compatible", "SDO"),
                             ("air_bme280_compatible", "CSB"),
                             ("light_bh1750_compatible", "ADDR")):
        entry = next(t for t in recipe_by_id(recipe_id)["terminals"]
                     if t["label"] == label)
        assert entry["binding"] == BIND_NOT_CONNECTED
        assert entry["binding_reason"] == "standard_default"


def test_a_bnc_socket_is_module_local_not_unconnected():
    entry = next(t for t in recipe_by_id("ph_gravity_v2_compatible")["terminals"]
                 if t["label"] == "BNC")
    assert entry["binding"] == BIND_MODULE_LOCAL
    assert entry["binding_reason"] == "electrode_attachment"


@pytest.mark.parametrize("recipe_id", ALL_IDS)
def test_resource_requirements_carry_only_board_capability_questions(recipe_id):
    """`pull: up` is what the firmware is told; `requires_internal_pull_up` is
    what the board must be able to do. They were one dict, and only the second
    may influence which pin the planner picks."""
    for entry in recipe_by_id(recipe_id)["resource_requirements"]:
        for key in entry["params"]:
            assert key in RESOURCE_PARAM_KEYS, f"{recipe_id}: {key}"


@pytest.mark.parametrize("recipe_id", ALL_IDS)
def test_config_defaults_are_a_runtime_projection_and_nothing_more(recipe_id):
    """Not a bag. A config default naming a pin or a type would let the catalog
    reach past the planner and choose hardware."""
    defaults = recipe_by_id(recipe_id)["config_defaults"]
    assert set(defaults) == {"params"}
    for key in defaults["params"]:
        assert key in CONFIG_DEFAULT_PARAM_KEYS, f"{recipe_id}: {key}"


def test_config_default_params_are_ones_the_runtime_actually_accepts():
    """A default the config validator rejects is a plan that fails at apply."""
    from nodegarden.onboarding.config_validator import _validate_params

    for recipe in SENSOR_RECIPES:
        params = recipe["config_defaults"]["params"]
        if not params:
            continue
        errors = []
        _validate_params("d_1", recipe["device_type"], dict(params), errors)
        assert errors == [], (recipe["recipe_id"], errors)


@pytest.mark.parametrize("recipe_id", ALL_IDS)
def test_external_parts_state_their_placement_structurally(recipe_id):
    """The guide has to draw the resistor across two specific points.
    "See the recipe" is not something a diagram can do."""
    recipe = recipe_by_id(recipe_id)
    labels = {entry["label"] for entry in recipe["terminals"]}
    for part in recipe["external_parts"]:
        assert len(part["between"]) == 2
        for endpoint in part["between"]:
            assert endpoint["kind"] in PART_ENDPOINT_KINDS
            if endpoint["kind"] == PART_TERMINAL:
                assert endpoint["terminal"] in labels
        # The prose survives too: it says WHY, which the structure cannot.
        assert part["placement"]


def test_the_ds18b20_pull_up_spans_the_data_wire_and_the_3v3_rail():
    part = recipe_by_id("water_temp_ds18b20_3wire")["external_parts"][0]
    probe, rail = part["between"]
    assert probe == {"kind": PART_TERMINAL, "terminal": "DQ"}
    assert rail == {"kind": PART_NET, "net": RAIL_3V3}


# ── Match provenance eligibility ───────────────────────────────


def test_custom_is_not_a_standard_match_method():
    """It is not a weaker match; it is the absence of one. A Standard plan
    applies the recipe's wiring to whatever is plugged in, and there is no
    evidence here that the thing plugged in is that recipe."""
    assert not is_standard_eligible_method("custom")
    for method in (AUTO_DETECTED, "exact_reference", VISUAL_MATCH):
        assert is_standard_eligible_method(method)


def test_auto_detection_is_the_only_method_the_hub_must_establish_itself():
    assert requires_hub_evidence(AUTO_DETECTED)
    for method in ("exact_reference", VISUAL_MATCH, "custom"):
        assert not requires_hub_evidence(method)


def test_every_recipe_offers_custom_so_unknown_hardware_stays_representable():
    """Correcting what `custom` MEANS must not remove the path. "Mine looks
    different" leads to another recipe or to Pro — it must lead somewhere."""
    for recipe in SENSOR_RECIPES:
        assert "custom" in recipe["match_methods"], recipe["recipe_id"]


@pytest.mark.parametrize("recipe_id", ALL_IDS)
def test_a_recipe_only_offers_a_method_it_can_actually_satisfy(recipe_id):
    """An offered method with nothing to check against is a button in the
    Hardware Step that can only ever end in a planner refusal."""
    recipe = recipe_by_id(recipe_id)
    if "exact_reference" in recipe["match_methods"]:
        assert recipe["reference_hardware"], recipe_id
    if VISUAL_MATCH in recipe["match_methods"]:
        assert recipe["identification"], recipe_id
    if AUTO_DETECTED in recipe["match_methods"]:
        assert recipe["detection"] != UNDETECTABLE, recipe_id

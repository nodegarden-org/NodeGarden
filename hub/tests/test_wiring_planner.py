"""The Standard WiringPlanner: determinism, refusals, and physical truth.

These tests read the production BoardProfile and SensorRecipe catalogs. They
pin exact GPIOs only where the number IS the fact under test — a canonical
acceptance plan, a pin the planner must never return — because a test carrying
its own copy of the board is how the repository ended up with four disagreeing
pin maps in the first place.

The failures being defended against are all ones that produce a plausible,
confident, wrong instruction: a pin the board does not expose, a probe wired
to the SPI flash, a plan built on hardware nobody checked, two modules quietly
fighting over one I2C address.
"""

import pytest

from nodegarden.boards import model as board_model
from nodegarden.boards.catalog import BOARD_PROFILES, as_map, pin_map
from nodegarden.recipes.catalog import SENSOR_RECIPES, recipe_by_id
from nodegarden.wiring import errors as err
from nodegarden.wiring.device_ids import DEVICE_ID_BASENAMES, allocate_device_ids
from nodegarden.wiring.model import (
    PLANNER_VERSION,
    PLAN_SCHEMA_VERSION,
    serialize_canonical,
    validate_plan,
)
from nodegarden.wiring.planner import plan_standard


# ── Request helpers ────────────────────────────────────────────
#
# Provenance is built from the catalog rather than restated, so a recipe that
# changes its identification hint cannot leave these tests asserting against a
# visual profile the product no longer has.

def visual(instance_key, recipe_id):
    recipe = recipe_by_id(recipe_id)
    return {
        "instance_key": instance_key,
        "recipe_id": recipe_id,
        "recipe_version": recipe["recipe_version"],
        "match_provenance": {
            "match_method": "visual_match",
            "visual_profile": recipe["identification"]["visual_profile"],
        },
    }


def reference(instance_key, recipe_id, index=0):
    recipe = recipe_by_id(recipe_id)
    entry = recipe["reference_hardware"][index]
    return {
        "instance_key": instance_key,
        "recipe_id": recipe_id,
        "recipe_version": recipe["recipe_version"],
        "match_provenance": {
            "match_method": "exact_reference",
            "reference": {"manufacturer": entry["manufacturer"],
                          "model": entry["model"]},
        },
    }


def detected(instance_key, recipe_id):
    recipe = recipe_by_id(recipe_id)
    return {
        "instance_key": instance_key,
        "recipe_id": recipe_id,
        "recipe_version": recipe["recipe_version"],
        "match_provenance": {"match_method": "auto_detected"},
    }


def custom(instance_key, recipe_id):
    recipe = recipe_by_id(recipe_id)
    return {
        "instance_key": instance_key,
        "recipe_id": recipe_id,
        "recipe_version": recipe["recipe_version"],
        "match_provenance": {"match_method": "custom"},
    }


BME280 = "air_bme280_compatible"
BMP280 = "air_bmp280_detected"
DS18B20 = "water_temp_ds18b20_3wire"
PH = "ph_gravity_v2_compatible"
EC_BUDGET = "ec_budget_tds_analog_compatible"
EC_BNC = "ec_bnc_k1_analog_compatible"
EC_PRO = "ec_industrial_continuous_unqualified"
BH1750 = "light_bh1750_compatible"
SOIL = "soil_capacitive_v12_compatible"
FLOAT = "level_float_switch_2wire"

BOSCH_DISCOVERED = {"i2c": ["bme280"], "onewire": {"ds18b20": []}}


def plan(board="bp_devkit30", *, requests, source="reported", **kwargs):
    return plan_standard(
        node_id="n1", board_profile_id=board, board_identity_source=source,
        requests=requests, **kwargs,
    )


def refuse(board="bp_devkit30", *, requests, source="reported", **kwargs):
    with pytest.raises(err.PlannerRefusal) as caught:
        plan(board, requests=requests, source=source, **kwargs)
    return caught.value.errors


def codes(errors):
    return {entry["code"] for entry in errors}


def gpio_of(plan_doc, device_id, terminal):
    device = next(d for d in plan_doc["devices"] if d["device_id"] == device_id)
    entry = next(t for t in device["resolved_terminals"]
                 if t["terminal"] == terminal)
    return entry["target"].get("gpio")


def targets(plan_doc, device_id):
    device = next(d for d in plan_doc["devices"] if d["device_id"] == device_id)
    return {t["terminal"]: t["target"] for t in device["resolved_terminals"]}


# ═══════════════════════════════════════════════════════════════
# 1. Canonical acceptance plans
# ═══════════════════════════════════════════════════════════════


def test_devkit30_canonical_alpha_node():
    """The realistic Alpha node, planned end to end.

    Pins are pinned as the intended deterministic result. They are DERIVED
    from bp_devkit30's own preferred_resources, not chosen here: D34/D35 lead
    the analog pool because they are dedicated ADC1 inputs, and D4 is the
    board's preferred OneWire pin.
    """
    result = plan(requests=[
        detected("air", BME280),
        visual("ec", EC_BUDGET),
        visual("soil", SOIL),
        visual("water", DS18B20),
    ], discovered=BOSCH_DISCOVERED)

    assert [d["device_id"] for d in result["devices"]] == [
        "air_1", "ec_1", "soil_1", "water_temp_1"]

    # The BME280 lands on the board's shared I2C pair, not on a pin of its own.
    air = targets(result, "air_1")
    assert air["SDA"]["kind"] == "shared_bus_line"
    assert (air["SDA"]["gpio"], air["SCL"]["gpio"]) == (21, 22)
    assert air["SDA"]["bus_id"] == air["SCL"]["bus_id"]

    # instance_key is the stated tie-break between two equally constrained ADC
    # requests, so "ec" takes the first preferred pin and "soil" the next.
    assert gpio_of(result, "ec_1", "AOUT") == 34
    assert gpio_of(result, "soil_1", "AOUT") == 35
    assert gpio_of(result, "water_temp_1", "DQ") == 4

    assert result["config_devices"] == {
        "air_1": {"type": "bme280", "pin": None, "rom": None},
        "ec_1": {"type": "analog_ec", "pin": 34, "rom": None},
        "soil_1": {"type": "analog_soil", "pin": 35, "rom": None},
        "water_temp_1": {"type": "ds18b20", "pin": 4, "rom": None},
    }


def test_devkit30_shares_one_power_net_and_one_ground_net():
    result = plan(requests=[
        detected("air", BME280),
        visual("ec", EC_BUDGET),
        visual("soil", SOIL),
        visual("water", DS18B20),
    ], discovered=BOSCH_DISCOVERED)

    nets = {net["net_id"]: net for net in result["shared_nets"]}
    assert set(nets) == {"3v3", "gnd"}
    assert nets["3v3"]["fanout"] == 4
    assert nets["gnd"]["fanout"] == 4
    # One 3V3 pin on this header and four devices wanting it: a branch, stated
    # as a branch rather than drawn as four wires into one hole.
    assert nets["3v3"]["board_pin_count"] == 1
    assert nets["3v3"]["distribution_required"] is True
    assert nets["gnd"]["board_pin_count"] == 2
    assert nets["gnd"]["distribution_required"] is True


def test_power_fanout_within_header_capacity_needs_no_branch():
    """Distribution is a fact about this plan, not a constant."""
    result = plan(requests=[visual("soil", SOIL)])
    net = next(n for n in result["shared_nets"] if n["net_id"] == "3v3")
    assert net["fanout"] == 1
    assert net["distribution_required"] is False


def test_devkit38_uses_preferred_pins_and_carries_printed_labels():
    """The 38-pin board exposes all six SPI-flash pins. They are right there
    on the header and they are lethal, so the plan must never reach one."""
    result = plan("bp_devkit38", requests=[
        visual("soil", SOIL),
        visual("water", DS18B20),
        visual("level", FLOAT),
    ])

    assert gpio_of(result, "soil_1", "AOUT") == 34
    assert gpio_of(result, "water_temp_1", "DQ") == 4
    # Printed labels survive into the plan; on this board they are not the
    # GPIO numbers, and the guide names what the silkscreen says.
    assert targets(result, "soil_1")["AOUT"]["board_label"] == "IO34"
    assert targets(result, "water_temp_1")["DQ"]["board_label"] == "IO4"

    flash_pins = {6, 7, 8, 9, 10, 11}
    assert not flash_pins & set(allocated_gpios(result))


def test_firebeetle_can_only_return_pins_the_header_exposes():
    """The historical bug: the FireBeetle standard pinout assigned EC to
    GPIO33, which that board does not bring out at all."""
    result = plan("bp_firebeetle", requests=[
        visual("ec", EC_BNC),
        visual("soil", SOIL),
        visual("water", DS18B20),
        detected("air", BME280),
    ], discovered=BOSCH_DISCOVERED)

    exposed = set(int(gpio) for gpio in pin_map("bp_firebeetle"))
    assert 32 not in exposed and 33 not in exposed
    assert set(allocated_gpios(result)) <= exposed
    # A2/A3 are the board's leading ADC1 pins and carry dual silkscreen.
    assert {gpio_of(result, "ec_1", "A"),
            gpio_of(result, "soil_1", "AOUT")} == {34, 35}
    assert targets(result, "soil_1")["AOUT"]["board_label"] in {"A2", "A3"}


def allocated_gpios(plan_doc):
    return [
        entry["target"]["gpio"]
        for device in plan_doc["devices"]
        for entry in device["resolved_terminals"]
        if entry["target"]["kind"] == "gpio"
    ]


# ═══════════════════════════════════════════════════════════════
# 2. Determinism
# ═══════════════════════════════════════════════════════════════


def test_the_same_request_always_produces_the_same_plan():
    requests = [detected("air", BME280), visual("soil", SOIL),
                visual("water", DS18B20)]
    first = plan(requests=requests, discovered=BOSCH_DISCOVERED)
    second = plan(requests=requests, discovered=BOSCH_DISCOVERED)
    assert serialize_canonical(first) == serialize_canonical(second)


def test_request_order_does_not_change_the_allocation():
    """A client that sends the same devices in a different order gets the same
    wiring. Otherwise a re-render could tell the user to move a probe."""
    forward = [detected("air", BME280), visual("ec", EC_BUDGET),
               visual("soil", SOIL), visual("water", DS18B20)]
    reversed_order = list(reversed(forward))

    assert serialize_canonical(plan(requests=forward,
                                    discovered=BOSCH_DISCOVERED)) == \
           serialize_canonical(plan(requests=reversed_order,
                                    discovered=BOSCH_DISCOVERED))


def test_replanning_an_unchanged_node_moves_nothing():
    requests = [visual("soil", SOIL), visual("water", DS18B20)]
    installed = plan(requests=requests)
    replanned = plan(requests=requests, previous_plan=installed)
    assert serialize_canonical(replanned) == serialize_canonical(installed)


def test_adding_a_sensor_does_not_rewire_the_existing_ones():
    """The whole point of carrying a previous plan: "add one sensor" must not
    become "rewire every sensor you already installed"."""
    installed = plan(requests=[visual("soil", SOIL), visual("water", DS18B20)])
    grown = plan(requests=[visual("soil", SOIL), visual("water", DS18B20),
                           visual("ec", EC_BUDGET)],
                 previous_plan=installed)

    assert gpio_of(grown, "soil_1", "AOUT") == gpio_of(installed, "soil_1",
                                                       "AOUT")
    assert gpio_of(grown, "water_temp_1", "DQ") == gpio_of(installed,
                                                           "water_temp_1", "DQ")
    assert grown["config_devices"]["soil_1"]["pin"] == \
        installed["config_devices"]["soil_1"]["pin"]


def test_a_replaced_device_does_not_inherit_the_old_ones_identity():
    """Same slot, different hardware. Inheriting the device id would attach the
    new probe's readings to the old probe's history."""
    installed = plan(requests=[visual("probe", EC_BUDGET)])
    replaced = plan(requests=[visual("probe", SOIL)], previous_plan=installed)
    assert installed["devices"][0]["device_id"] == "ec_1"
    assert replaced["devices"][0]["device_id"] == "soil_1"


# ═══════════════════════════════════════════════════════════════
# 3. Board identity and eligibility
# ═══════════════════════════════════════════════════════════════


def test_unknown_board_identity_cannot_be_planned():
    """Migration 010 kept the board_profile_id the old guessing path wrote.
    Those values look exactly like real ones."""
    errors = refuse(requests=[visual("soil", SOIL)], source="unknown")
    assert codes(errors) == {err.BOARD_IDENTITY_REQUIRED}
    assert errors[0]["context"]["board_identity_source"] == "unknown"


@pytest.mark.parametrize("source", ["reported", "manual"])
def test_established_board_identity_is_accepted(source):
    result = plan(requests=[visual("soil", SOIL)], source=source)
    assert result["board"]["board_identity_source"] == source
    assert result["board"]["board_profile_id"] == "bp_devkit30"


def test_esp32cam_is_refused_before_any_pin_is_chosen():
    """Ten header GPIOs, and the camera, SD slot, console and strapping pins
    have claims on nearly all of them. There is no honest plan to produce."""
    errors = refuse("bp_esp32cam", requests=[visual("soil", SOIL)])
    assert codes(errors) == {err.BOARD_NOT_STANDARD_PLANNABLE}
    assert errors[0]["context"]["reason"] == "board_resources_reserved"


def test_board_eligibility_is_a_profile_fact_not_a_planner_branch():
    """A planner that branched on a board id would be a board decision written
    down in the wrong file: invisible to anyone reading the profile, and
    duplicated the next time a board joins the list.

    Comments and docstrings may name boards — explaining bp_devkit30's legacy
    identity problem is exactly what prose is for. Executable code may not.
    """
    import io
    import tokenize

    import nodegarden.wiring.planner as planner_module

    source = open(planner_module.__file__, encoding="utf-8").read()
    executable = " ".join(
        token.string
        for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type not in (tokenize.COMMENT, tokenize.STRING)
    )
    for entry in BOARD_PROFILES:
        assert entry["board_profile_id"] not in executable


# ═══════════════════════════════════════════════════════════════
# 4. Match provenance
# ═══════════════════════════════════════════════════════════════


def test_visual_match_is_accepted_and_recorded_as_a_visual_match():
    result = plan(requests=[visual("soil", SOIL)])
    provenance = result["devices"][0]["match_provenance"]
    assert provenance["match_method"] == "visual_match"
    assert provenance["match_evidence"]["kind"] == "visual"
    assert provenance["recipe_id"] == SOIL


def test_visual_match_against_another_recipes_profile_is_refused():
    request = visual("soil", SOIL)
    request["match_provenance"]["visual_profile"] = "small_bnc_analog_ph_board"
    errors = refuse(requests=[request])
    assert codes(errors) == {err.INVALID_MATCH_PROVENANCE}
    assert errors[0]["context"]["reason"] == "visual_profile_mismatch"


def test_exact_reference_is_accepted_only_for_real_reference_hardware():
    accepted = plan(requests=[reference("ph", PH)])
    evidence = accepted["devices"][0]["match_provenance"]["match_evidence"]
    assert evidence["kind"] == "reference"
    assert evidence["manufacturer"] == "DFRobot"

    invented = reference("ph", PH)
    invented["match_provenance"]["reference"] = {"manufacturer": "Acme",
                                                 "model": "pH 9000"}
    errors = refuse(requests=[invented])
    assert codes(errors) == {err.INVALID_MATCH_PROVENANCE}
    assert errors[0]["context"]["reason"] == "reference_not_in_recipe"


def test_auto_detected_requires_the_hubs_own_discovery_evidence():
    """Client-provided auto-detection is not authority. A frontend asserting
    a chip id it did not read is exactly the thing this refuses."""
    accepted = plan(requests=[detected("air", BME280)],
                    discovered=BOSCH_DISCOVERED)
    evidence = accepted["devices"][0]["match_provenance"]["match_evidence"]
    assert evidence["kind"] == "i2c_chip_id"
    assert evidence["source"] == "node_discovery"

    errors = refuse(requests=[detected("air", BME280)],
                    discovered={"i2c": [], "onewire": {"ds18b20": []}})
    assert codes(errors) == {err.INVALID_MATCH_PROVENANCE}
    assert errors[0]["context"]["reason"] == "auto_detection_not_evidenced"


def test_custom_hardware_cannot_masquerade_as_a_standard_match():
    """"Mine looks different" is a supported path. It is not a Standard one:
    a Standard plan applies the recipe's wiring to whatever is plugged in."""
    errors = refuse(requests=[custom("soil", SOIL)])
    assert codes(errors) == {err.CUSTOM_HARDWARE_REQUIRES_PRO}
    assert errors[0]["context"]["match_method"] == "custom"


def test_a_recipe_that_does_not_offer_a_method_refuses_it():
    request = visual("air", BMP280)
    errors = refuse(requests=[request], discovered=BOSCH_DISCOVERED)
    assert err.INVALID_MATCH_PROVENANCE in codes(errors)


def test_detected_only_hardware_is_honoured_when_the_node_found_it():
    result = plan(requests=[detected("air", BMP280)],
                  discovered={"i2c": ["bmp280"], "onewire": {"ds18b20": []}})
    assert result["config_devices"]["air_1"]["type"] == "bmp280"


def test_detected_only_hardware_is_refused_when_it_was_not_detected():
    """Standard Mode never proposes a BMP280 — proposing it would mean
    recommending the sensor that does less."""
    errors = refuse(requests=[detected("air", BMP280)],
                    discovered={"i2c": ["bme280"], "onewire": {"ds18b20": []}})
    assert err.DETECTED_ONLY_NOT_DETECTED in codes(errors)


def test_pro_hardware_is_refused_by_the_standard_planner():
    errors = refuse(requests=[custom("ec", EC_PRO)])
    assert err.RECIPE_NOT_STANDARD_SUPPORTED in codes(errors)


def test_no_planner_output_carries_a_confidence_score():
    result = plan(requests=[detected("air", BME280), visual("soil", SOIL)],
                  discovered=BOSCH_DISCOVERED)
    document = serialize_canonical(result)
    for forbidden in ("confidence", "score", "probability", "certainty"):
        assert forbidden not in document


# ═══════════════════════════════════════════════════════════════
# 5. Recipe identity and versions
# ═══════════════════════════════════════════════════════════════


def test_an_unknown_recipe_is_refused_by_name():
    request = visual("soil", SOIL)
    request["recipe_id"] = "soil_imaginary_v9"
    errors = refuse(requests=[request])
    assert codes(errors) == {err.UNKNOWN_RECIPE}


def test_a_stale_recipe_version_is_refused_rather_than_upgraded():
    """A version bump is a claim that a stored match may no longer describe
    what is installed. Silently planning the new one spends that signal."""
    request = visual("soil", SOIL)
    request["recipe_version"] = 99
    errors = refuse(requests=[request])
    assert codes(errors) == {err.RECIPE_VERSION_MISMATCH}
    assert errors[0]["context"]["catalog_version"] == 1


# ═══════════════════════════════════════════════════════════════
# 6. Compatibility
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize("ec_recipe", [EC_BUDGET, EC_BNC])
def test_ph_and_conductivity_cannot_be_planned_on_one_node(ec_recipe):
    """EC excitation couples into a high-impedance pH electrode sharing the
    same water and ground. NodeGarden has no isolation hardware."""
    errors = refuse(requests=[reference("ph", PH), visual("ec", ec_recipe)])
    assert codes(errors) == {err.RECIPE_COMPATIBILITY_CONFLICT}
    context = errors[0]["context"]
    assert context["reason_code"] == "shared_water_interference"
    assert context["declared_by"] == PH
    assert context["category"] == "conductivity_excitation"


@pytest.mark.parametrize("ec_recipe", [EC_BUDGET, EC_BNC])
def test_the_ph_conductivity_conflict_is_symmetric(ec_recipe):
    """Only pH declares it. Asking from the EC side must still find it, or
    the refusal would depend on which device the planner saw first."""
    forward = refuse(requests=[reference("ph", PH), visual("ec", ec_recipe)])
    backward = refuse(requests=[visual("ec", ec_recipe), reference("ph", PH)])
    assert forward == backward


def test_two_modules_at_one_i2c_address_are_a_conflict_not_a_guess():
    """Standard Mode leaves SDO/ADDR unconnected, so both really do answer at
    their default. Assuming the user's strap is different would be a fiction
    the guide would then have to tell them."""
    errors = refuse(requests=[detected("air", BME280), detected("air2", BMP280)],
                    discovered={"i2c": ["bme280", "bmp280"],
                                "onewire": {"ds18b20": []}})
    assert codes(errors) == {err.I2C_ADDRESS_CONFLICT}
    assert errors[0]["context"]["address"] == "0x76"


def test_i2c_devices_with_different_defaults_share_the_bus():
    result = plan(requests=[detected("air", BME280), visual("light", BH1750)],
                  discovered=BOSCH_DISCOVERED)
    bus = result["shared_buses"][0]
    assert [m["device_id"] for m in bus["members"]] == ["air_1", "light_1"]
    assert {m["standard_address"] for m in bus["members"]} == {"0x76", "0x23"}
    # One bus, one SDA, one SCL. Not a bus per sensor.
    assert len(result["shared_buses"]) == 1
    assert gpio_of(result, "air_1", "SDA") == gpio_of(result, "light_1", "SDA")


def test_the_plan_never_invents_an_i2c_address_field_for_the_node():
    """The firmware has no address field: drivers probe their candidates and
    verify the chip id. The plan models that rather than fabricating config."""
    result = plan(requests=[detected("air", BME280)],
                  discovered=BOSCH_DISCOVERED)
    assert "address" not in result["config_devices"]["air_1"]
    member = result["shared_buses"][0]["members"][0]
    assert member["address_mode"] == "runtime_probed"
    assert member["candidate_addresses"] == ["0x76", "0x77"]


# ═══════════════════════════════════════════════════════════════
# 7. Board restrictions
# ═══════════════════════════════════════════════════════════════


def restricted_gpios(board_profile_id, severity):
    return {
        entry["gpio"]
        for entry in pin_map(board_profile_id).values()
        if any(r["severity"] == severity
               for r in board_model.active_restrictions(entry))
    }


@pytest.mark.parametrize("board_profile_id", ["bp_devkit30", "bp_devkit38",
                                              "bp_firebeetle"])
@pytest.mark.parametrize("severity", ["hard", "standard_exclusion",
                                      "pro_warning", "conditional"])
def test_no_restricted_pin_is_ever_allocated(board_profile_id, severity):
    """Standard Mode offers a pin only with no active restriction at all.
    An unresolved conditional counts as active: "we could not tell whether the
    SD card owns this pin" must not read as "the pin is free"."""
    requests = [visual("soil", SOIL), visual("water", DS18B20),
                visual("level", FLOAT)]
    result = plan(board_profile_id, requests=requests)
    assert not restricted_gpios(board_profile_id, severity) & set(
        allocated_gpios(result))


def test_the_planner_never_uses_the_boards_reserved_i2c_pins_for_a_sensor():
    result = plan(requests=[visual("soil", SOIL), visual("water", DS18B20),
                            visual("level", FLOAT)])
    assert not {21, 22} & set(allocated_gpios(result))


def test_preferred_resources_lead_and_safe_pins_follow():
    """Preference is a preference. A pin absent from preferred_resources is
    still physically there and still offerable — it simply ranks after."""
    preferred = BOARD_PROFILES[0]["preferred_resources"]["digital"]
    result = plan(requests=[visual("a", FLOAT), visual("b", FLOAT),
                            visual("c", FLOAT), visual("d", FLOAT)])
    allocated = allocated_gpios(result)
    assert set(preferred) <= set(allocated)
    # The fourth had to come from outside the preference pool, and did.
    assert len(allocated) == 4


# ═══════════════════════════════════════════════════════════════
# 8. Exclusive resources
# ═══════════════════════════════════════════════════════════════


def test_two_probes_of_one_recipe_stay_two_physical_devices():
    """Deduplicating by recipe_id would silently merge two probes into one,
    and the user would find out by having one temperature."""
    result = plan(requests=[visual("north", DS18B20), visual("south", DS18B20)])
    assert [d["device_id"] for d in result["devices"]] == [
        "water_temp_1", "water_temp_2"]
    pins = {entry["pin"] for entry in result["config_devices"].values()}
    assert len(pins) == 2


def test_onewire_is_exclusive_per_probe():
    """Multidrop is a OneWire feature the runtime does not honour: the driver
    reads index 0 of whatever answers, so a second probe on one pin would
    silently return the first probe's temperature."""
    result = plan(requests=[visual("north", DS18B20), visual("south", DS18B20)])
    assert gpio_of(result, "water_temp_1", "DQ") != \
        gpio_of(result, "water_temp_2", "DQ")


def test_adc_inputs_are_exclusive():
    result = plan(requests=[visual("soil", SOIL), visual("ec", EC_BUDGET)])
    assert gpio_of(result, "soil_1", "AOUT") != gpio_of(result, "ec_1", "AOUT")


def test_every_allocated_adc_pin_is_on_adc1():
    """ADC2 shares its hardware with the Wi-Fi radio, which is always up."""
    result = plan(requests=[visual("soil", SOIL), visual("ec", EC_BUDGET)])
    pins = as_map(BOARD_PROFILES[0]["pins"])
    for device_id in ("soil_1", "ec_1"):
        gpio = result["config_devices"][device_id]["pin"]
        assert pins[str(gpio)]["adc"] == "adc1"


def test_a_float_switch_only_lands_on_a_pin_with_an_internal_pull_up():
    """A passive dry contact drives nothing. On GPIO34-39 — which have no pull
    resistors at all — the input floats and reports noise."""
    result = plan(requests=[visual("level", FLOAT)])
    gpio = result["config_devices"]["level_1"]["pin"]
    assert as_map(BOARD_PROFILES[0]["pins"])[str(gpio)]["internal_pull"] is True
    assert gpio not in {34, 35, 36, 39}


def test_inverted_is_a_config_default_and_never_a_resource_requirement():
    """It is no more possible on one board than another. Reading it as a
    resource fact would let a driver setting participate in pin selection."""
    recipe = recipe_by_id(FLOAT)
    digital = next(r for r in recipe["resource_requirements"]
                   if r["kind"] == "digital_input")
    assert "inverted" not in digital["params"]
    assert digital["params"] == {"requires_internal_pull_up": True}

    result = plan(requests=[visual("level", FLOAT)])
    assert result["config_devices"]["level_1"]["params"] == {
        "pull": "up", "inverted": False}


def test_adc_exhaustion_is_reported_as_exhaustion_with_the_resource_named():
    """Six ADC1 pins on this board; seven analog probes is not a plan."""
    requests = [visual(f"soil{index}", SOIL) for index in range(7)]
    errors = refuse(requests=requests)
    assert codes(errors) == {err.RESOURCE_EXHAUSTED}
    context = errors[0]["context"]
    assert context["resource"] == "adc_input"
    assert context["requested"] == 7
    assert context["available"] == 6
    assert context["board_profile_id"] == "bp_devkit30"
    assert len(context["requesting"]) == 7


def test_exhaustion_returns_no_partial_plan():
    with pytest.raises(err.PlannerRefusal) as caught:
        plan(requests=[visual(f"soil{i}", SOIL) for i in range(7)])
    assert not hasattr(caught.value, "plan")


def test_a_board_with_no_suitable_resource_says_unavailable_not_exhausted():
    """The FireBeetle exposes four ADC1 pins; five probes exhausts them."""
    errors = refuse("bp_firebeetle",
                    requests=[visual(f"soil{i}", SOIL) for i in range(5)])
    assert codes(errors) == {err.RESOURCE_EXHAUSTED}
    assert errors[0]["context"]["available"] == 4


# ═══════════════════════════════════════════════════════════════
# 9. Terminals and external parts
# ═══════════════════════════════════════════════════════════════


def test_optional_terminals_are_resolved_explicitly_not_omitted():
    """The user can SEE these pads. An instruction that silently skips one
    reads as an instruction that forgot it."""
    result = plan(requests=[detected("air", BME280), visual("light", BH1750)],
                  discovered=BOSCH_DISCOVERED)

    air = targets(result, "air_1")
    assert air["SDO"] == {"kind": "not_connected", "reason": "standard_default"}
    assert air["CSB"]["kind"] == "not_connected"
    assert targets(result, "light_1")["ADDR"] == {
        "kind": "not_connected", "reason": "standard_default"}


def test_a_module_local_terminal_is_not_reported_as_unconnected():
    """The electrode goes on the BNC. Calling it a spare pad would tell the
    user to leave the probe off."""
    result = plan(requests=[reference("ph", PH)])
    assert targets(result, "ph_1")["BNC"] == {
        "kind": "module_local", "reason": "electrode_attachment"}


def test_every_visible_terminal_appears_in_the_plan():
    result = plan(requests=[detected("air", BME280)],
                  discovered=BOSCH_DISCOVERED)
    catalog_labels = [t["label"] for t in recipe_by_id(BME280)["terminals"]]
    planned = [t["terminal"] for t in result["devices"][0]["resolved_terminals"]]
    assert planned == catalog_labels


def test_the_ds18b20_pull_up_is_placed_between_resolved_points():
    """The required part with no other home in the product. The guide must not
    have to read the recipe back to find out where it goes."""
    result = plan(requests=[visual("water", DS18B20)])
    part = result["devices"][0]["external_parts"][0]

    assert part["part_id"] == "pullup_4k7"
    assert part["required"] is True
    probe, rail = part["endpoints"]
    assert probe["terminal"] == "DQ"
    assert probe["target"]["kind"] == "gpio"
    assert probe["target"]["gpio"] == result["config_devices"][
        "water_temp_1"]["pin"]
    assert rail["kind"] == "shared_net"
    assert rail["board_rail"] == "3v3"


def test_a_recipe_with_no_external_parts_carries_an_empty_list():
    result = plan(requests=[visual("soil", SOIL)])
    assert result["devices"][0]["external_parts"] == []


# ═══════════════════════════════════════════════════════════════
# 10. Multi-output devices and device ids
# ═══════════════════════════════════════════════════════════════


def test_one_bme280_is_one_planned_device_with_three_measurements():
    """Three recipes for one chip would let a plan allocate it twice."""
    result = plan(requests=[detected("air", BME280)],
                  discovered=BOSCH_DISCOVERED)
    assert len(result["devices"]) == 1
    assert len(result["config_devices"]) == 1
    assert [entry["measurement"] for entry in result["devices"][0]["provides"]] \
        == ["air_temperature", "humidity", "air_pressure"]
    assert [entry["measurement_id"] for entry in result["devices"][0]["provides"]] \
        == ["air_temp_1", "humidity_1", "pressure_1"]


def test_a_bmp280_is_one_device_with_two_outputs():
    result = plan(requests=[detected("air", BMP280)],
                  discovered={"i2c": ["bmp280"], "onewire": {"ds18b20": []}})
    assert len(result["config_devices"]) == 1
    assert [entry["measurement_id"] for entry in result["devices"][0]["provides"]] \
        == ["air_temp_1", "pressure_1"]


def test_device_ids_cannot_collide_inside_one_plan():
    result = plan(requests=[visual(f"soil{i}", SOIL) for i in range(5)]
                  + [visual("water", DS18B20)])
    ids = [d["device_id"] for d in result["devices"]]
    assert len(ids) == len(set(ids))
    assert set(ids) == set(result["config_devices"])


def test_the_basename_map_covers_the_runtime_device_type_taxonomy():
    """A device type with no basename would fall back to its own name and
    start a second naming convention by accident."""
    from nodegarden.onboarding.config_validator import DEVICE_OUTPUTS
    assert set(DEVICE_ID_BASENAMES) == set(DEVICE_OUTPUTS)


def test_the_allocator_is_a_pure_deterministic_function():
    requests = [("b", "analog_soil"), ("a", "analog_soil"),
                ("c", "ds18b20")]
    assert allocate_device_ids(requests) == allocate_device_ids(requests)
    assert allocate_device_ids(requests) == {
        "b": "soil_1", "a": "soil_2", "c": "water_temp_1"}


def test_a_preserved_id_of_the_wrong_type_is_dropped_rather_than_corrected():
    """A corrected id is a new id, and the caller would not know."""
    assigned = allocate_device_ids([("a", "analog_soil")],
                                   preserved={"a": "ph_1"})
    assert assigned == {"a": "soil_1"}


# ═══════════════════════════════════════════════════════════════
# 11. Operational settings
# ═══════════════════════════════════════════════════════════════


def test_an_operational_setting_reaches_the_config_and_nothing_else():
    request = visual("soil", SOIL)
    request["operational_settings"] = {"interval_seconds": 120}
    result = plan(requests=[request])

    assert result["config_intervals"]["soil_1"] == 120
    # And it changed nothing physical.
    assert result["config_devices"]["soil_1"]["pin"] == \
        plan(requests=[visual("soil", SOIL)])["config_devices"]["soil_1"]["pin"]


@pytest.mark.parametrize("settings", [
    {"pin": 33},
    {"type": "analog_ph"},
    {"pull": "down"},
    {"sda": 21},
])
def test_operational_settings_can_never_touch_hardware(settings):
    request = visual("soil", SOIL)
    request["operational_settings"] = settings
    errors = refuse(requests=[request])
    assert codes(errors) == {err.INVALID_OPERATIONAL_SETTING}


def test_an_interval_the_node_would_reject_is_refused_before_apply():
    """The planner runs the real config validator, so a plan can never be
    returned that the apply path would then throw out."""
    errors = refuse(requests=[visual("soil", SOIL)], power_policy="battery")
    assert codes(errors) == {err.INVALID_OPERATIONAL_SETTING}
    assert errors[0]["context"]["config_error"] == "too_low"


def test_a_battery_node_plans_once_a_legal_interval_is_supplied():
    request = visual("soil", SOIL)
    request["operational_settings"] = {"interval_seconds": 900}
    result = plan(requests=[request], power_policy="battery")
    assert result["config_intervals"]["soil_1"] == 900


# ═══════════════════════════════════════════════════════════════
# 12. Request shape
# ═══════════════════════════════════════════════════════════════


def test_two_requests_sharing_an_instance_key_are_refused():
    errors = refuse(requests=[visual("same", SOIL), visual("same", DS18B20)])
    assert codes(errors) == {err.DUPLICATE_INSTANCE_KEY}


def test_an_empty_request_is_refused_rather_than_planned_as_nothing():
    errors = refuse(requests=[])
    assert codes(errors) == {err.EMPTY_PLAN_REQUEST}


def test_every_refusal_is_structured_and_carries_no_python_text():
    errors = refuse(requests=[custom("soil", SOIL), visual("water", DS18B20)],
                    source="unknown")
    for entry in errors:
        assert entry["code"] in err.PLANNER_ERROR_CODES
        assert isinstance(entry["context"], dict)
        assert "Traceback" not in entry["message"]
        assert "Error:" not in entry["message"]


# ═══════════════════════════════════════════════════════════════
# 13. Plan document
# ═══════════════════════════════════════════════════════════════


def test_a_finished_plan_validates_against_its_own_structural_rules():
    result = plan(requests=[detected("air", BME280), visual("soil", SOIL),
                            visual("water", DS18B20), visual("level", FLOAT)],
                  discovered=BOSCH_DISCOVERED)
    assert validate_plan(result, board_model.project_pin_map(
        as_map(BOARD_PROFILES[0]["pins"]))) == []


def test_the_plan_states_its_schema_planner_version_and_mode():
    result = plan(requests=[visual("soil", SOIL)])
    assert result["plan_schema_version"] == PLAN_SCHEMA_VERSION
    assert result["planner_version"] == PLANNER_VERSION
    assert result["planner_mode"] == "standard"


def test_recipe_provenance_lives_in_the_plan_and_never_in_the_config():
    """The node needs a driver and a pin. Everything else is provenance
    leaking onto a device that cannot use it."""
    result = plan(requests=[visual("ec", EC_BUDGET)])

    device = result["devices"][0]
    assert device["recipe_id"] == EC_BUDGET
    assert device["recipe_version"] == 1
    assert device["match_provenance"]["match_method"] == "visual_match"

    config = result["config_devices"]["ec_1"]
    assert set(config) == {"type", "pin", "rom"}
    for forbidden in ("recipe_id", "recipe_version", "match_method",
                      "match_provenance", "visual_profile", "instance_key"):
        assert forbidden not in config


def test_two_ec_recipes_are_distinguishable_only_through_the_plan():
    """Both resolve to analog_ec. Without the plan, Node Detail could never
    say which probe is in the reservoir."""
    budget = plan(requests=[visual("ec", EC_BUDGET)])
    bnc = plan(requests=[reference("ec", EC_BNC)])

    assert budget["config_devices"] == bnc["config_devices"]
    assert budget["devices"][0]["recipe_id"] != bnc["devices"][0]["recipe_id"]


def test_planner_facts_name_the_shared_bus_and_the_required_branch():
    result = plan(requests=[detected("air", BME280), visual("light", BH1750),
                            visual("soil", SOIL), visual("water", DS18B20)],
                  discovered=BOSCH_DISCOVERED)
    fact_codes = {entry["code"] for entry in result["planner_facts"]}
    assert "i2c_bus_shared" in fact_codes
    assert "power_distribution_required" in fact_codes


# ═══════════════════════════════════════════════════════════════
# 14. Catalog reachability
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize(
    "recipe_id",
    [entry["recipe_id"] for entry in SENSOR_RECIPES
     if entry["support_level"] == "standard"],
)
def test_every_standard_recipe_can_actually_be_planned_alone(recipe_id):
    """A recipe the planner cannot host is a Hardware Step entry that ends in
    a refusal every time it is chosen."""
    recipe = recipe_by_id(recipe_id)
    method = ("visual_match" if "visual_match" in recipe["match_methods"]
              else "exact_reference")
    request = (visual("only", recipe_id) if method == "visual_match"
               else reference("only", recipe_id))
    result = plan(requests=[request])
    assert len(result["config_devices"]) == 1

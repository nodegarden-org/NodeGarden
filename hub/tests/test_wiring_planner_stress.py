"""Adversarial qualification of the Standard WiringPlanner.

This module is deliberately hostile. It submits requests no user would create —
fifty float switches, every recipe at once, a hundred probes on a board with
six ADC pins — because the question is not whether the planner handles the
happy path. It is whether it fails HONESTLY and QUICKLY when it cannot, and
whether it ever quietly succeeds at something it should not.

Board capacities are never hardcoded. Every count comes from the BoardProfile
by way of ``capacity()``, because a stress suite carrying its own copy of the
pin truth would pass forever after the board it describes stopped being real.

The defect this pass found and this module now guards
-----------------------------------------------------
The allocator was a depth-first walk with a global node budget. On a request
near the board's joint capacity it could spend the entire budget proving one
deep subtree infeasible, and report ``resource_exhausted`` for a request that
had a valid plan one backtrack away. Five soil probes and fifteen float
switches on a DevKit — twenty devices for twenty usable pins — was refused with
"room for 6, 5 requested" printed underneath it.

``test_no_satisfiable_request_is_ever_refused`` is the regression: an
independent maximum-matching oracle decides feasibility, and the planner must
agree with it on every case.
"""

import itertools
import time

import pytest

from nodegarden.boards import model as board_model
from nodegarden.boards.catalog import BOARD_PROFILES, as_map, profile
from nodegarden.onboarding.config_validator import MAX_INTERVAL
from nodegarden.recipes import model as recipe_model
from nodegarden.recipes.catalog import SENSOR_RECIPES, recipe_by_id
from nodegarden.wiring import errors as err
from nodegarden.wiring.model import (
    electrical_projection,
    plan_fingerprint,
    serialize_canonical,
)
from nodegarden.wiring.planner import _candidates, plan_standard

from wiring_stress_support import (
    BH1750,
    BME280,
    BMP280,
    BOSCH_DISCOVERED,
    CAMERA_BOARD,
    DS18B20,
    EC_BNC,
    EC_BUDGET,
    EC_PRO,
    FLOAT,
    KIND_RECIPE,
    NOTHING_DISCOVERED,
    PH,
    SOIL,
    STANDARD_BOARDS,
    capacity,
    codes,
    custom,
    detected,
    many,
    maximal_plan_specs,
    plan_or_refusal,
    reference,
    request_for,
    usable_pin_pool,
    visual,
)


def plan(board="bp_devkit30", *, requests, **kwargs):
    result, errors = plan_or_refusal(board, requests, **kwargs)
    assert result is not None, f"expected a plan, got {codes(errors)}"
    return result


def refuse(board="bp_devkit30", *, requests, **kwargs):
    result, errors = plan_or_refusal(board, requests, **kwargs)
    assert result is None, "expected a refusal, got a plan"
    return errors


def gpios_of(plan_doc):
    """Every exclusively allocated GPIO in a plan."""
    return [entry["target"]["gpio"]
            for device in plan_doc["devices"]
            for entry in device["resolved_terminals"]
            if entry["target"]["kind"] == "gpio"]


# ═══════════════════════════════════════════════════════════════
# 1. The feasibility oracle
# ═══════════════════════════════════════════════════════════════
#
# Assigning one pin per requirement with no pin used twice IS maximum bipartite
# matching. Matching is exact and polynomial, so it is an independent second
# opinion about whether a refused request was actually satisfiable — derived
# from the board catalog rather than from the planner's own allocator.


def _matching_size(candidate_lists):
    holder: dict[int, int] = {}

    def augment(index, seen):
        for gpio in candidate_lists[index]:
            if gpio in seen:
                continue
            seen.add(gpio)
            if gpio not in holder or augment(holder[gpio], seen):
                holder[gpio] = index
                return True
        return False

    return sum(augment(index, set()) for index in range(len(candidate_lists)))


def satisfiable(board_id, requests, runtime_facts=None):
    """Does ANY valid exclusive assignment exist for this request set?"""
    board = profile(board_id)
    pin_map = as_map(board["pins"])
    lists = []
    for request in requests:
        recipe = recipe_by_id(request["recipe_id"])
        for requirement in recipe["resource_requirements"]:
            if requirement["kind"] not in KIND_RECIPE:
                continue
            lists.append(_candidates(board, pin_map, runtime_facts or {},
                                     requirement["kind"], requirement))
    return _matching_size(lists) == len(lists)


def test_no_satisfiable_request_is_ever_refused():
    """The regression for the bounded-search defect.

    Every mixed combination up to just past each board's joint capacity, judged
    by an independent matching oracle. A refusal the oracle disagrees with is a
    user being told to remove a sensor that would in fact have fitted.
    """
    disagreements = []
    for board_id in STANDARD_BOARDS:
        analog_cap = capacity(board_id, "adc_input")
        digital_cap = capacity(board_id, "digital_input")
        for soil, floats in itertools.product(
            range(0, analog_cap + 2), range(0, digital_cap + 2),
        ):
            if soil + floats == 0:
                continue
            requests = many(SOIL, soil, "s") + many(FLOAT, floats, "f")
            result, _errors = plan_or_refusal(board_id, requests)
            expected = satisfiable(board_id, requests)
            if (result is not None) != expected:
                disagreements.append(
                    (board_id, soil, floats,
                     "refused a satisfiable request" if expected
                     else "planned an unsatisfiable request"))
    assert disagreements == []


def test_the_oracle_and_the_planner_agree_on_three_way_mixtures():
    """OneWire overlaps both other pools, so it is the shape most able to
    strand an allocator that commits greedily."""
    disagreements = []
    for board_id in STANDARD_BOARDS:
        analog_cap = capacity(board_id, "adc_input")
        onewire_cap = capacity(board_id, "onewire_bus")
        for soil, ds18, floats in itertools.product(
            range(0, analog_cap + 2), range(0, 6), range(0, onewire_cap + 2, 2),
        ):
            if soil + ds18 + floats == 0:
                continue
            requests = (many(SOIL, soil, "s") + many(DS18B20, ds18, "d")
                        + many(FLOAT, floats, "f"))
            result, _errors = plan_or_refusal(board_id, requests)
            if (result is not None) != satisfiable(board_id, requests):
                disagreements.append((board_id, soil, ds18, floats))
    assert disagreements == []


# ═══════════════════════════════════════════════════════════════
# 2. Saturation, per resource class
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize("board_id", STANDARD_BOARDS)
def test_analog_saturation_walks_cleanly_up_to_capacity_and_refuses_past_it(
    board_id,
):
    cap = capacity(board_id, "adc_input")
    for count in range(1, cap + 1):
        result = plan(board_id, requests=many(SOIL, count, "s"))
        allocated = gpios_of(result)
        assert len(allocated) == count == len(set(allocated))

    for count in (cap + 1, cap + 2, cap + 5, 20, 50):
        errors = refuse(board_id, requests=many(SOIL, count, "s"))
        assert codes(errors) == {err.RESOURCE_EXHAUSTED}
        context = errors[0]["context"]
        assert context["resource"] == "adc_input"
        assert context["requested"] == count
        assert context["available"] == cap


@pytest.mark.parametrize("board_id", STANDARD_BOARDS)
def test_digital_saturation_walks_cleanly_up_to_capacity(board_id):
    cap = capacity(board_id, "digital_input")
    for count in (1, 2, 4, 6, 8, cap - 1, cap):
        if count < 1:
            continue
        result = plan(board_id, requests=many(FLOAT, count, "f"))
        assert len(set(gpios_of(result))) == count

    for count in (cap + 1, cap + 2, 50):
        errors = refuse(board_id, requests=many(FLOAT, count, "f"))
        assert codes(errors) == {err.RESOURCE_EXHAUSTED}
        assert errors[0]["context"]["available"] == cap


@pytest.mark.parametrize("board_id", STANDARD_BOARDS)
def test_ds18b20_saturation_gives_every_probe_its_own_pin_and_resistor(
    board_id,
):
    """One probe per OneWire pin is the current contract. Multidrop is not
    Alpha behaviour, and a planner that quietly collapsed eight probes onto one
    pin would be describing a bus nobody built."""
    cap = capacity(board_id, "onewire_bus")
    for count in (1, 2, 3, 4, 5, 8, cap):
        result = plan(board_id, requests=many(DS18B20, count, "d"))
        allocated = gpios_of(result)
        assert len(allocated) == count == len(set(allocated)), (
            "probes were collapsed onto a shared pin")
        for device in result["devices"]:
            parts = device["external_parts"]
            assert [part["part_id"] for part in parts] == ["pullup_4k7"], (
                "a probe lost its pull-up resistor")
            anchored = [endpoint for part in parts
                        for endpoint in part["endpoints"]
                        if endpoint["kind"] == "sensor_terminal"]
            assert anchored and all(
                endpoint["device_id"] == device["device_id"]
                for endpoint in anchored)

    for count in (cap + 1, 20):
        errors = refuse(board_id, requests=many(DS18B20, count, "d"))
        assert codes(errors) == {err.RESOURCE_EXHAUSTED}


# ═══════════════════════════════════════════════════════════════
# 3. Exact capacity, and exactly one past it
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize("board_id", STANDARD_BOARDS)
@pytest.mark.parametrize("kind", tuple(KIND_RECIPE))
def test_exactly_capacity_succeeds_and_one_more_refuses(board_id, kind):
    """The off-by-one guard, for every exclusive class on every board."""
    cap = capacity(board_id, kind)
    recipe_id = KIND_RECIPE[kind]

    result = plan(board_id, requests=many(recipe_id, cap, "x"))
    assert len(set(gpios_of(result))) == cap

    errors = refuse(board_id, requests=many(recipe_id, cap + 1, "x"))
    assert codes(errors) == {err.RESOURCE_EXHAUSTED}
    assert errors[0]["context"]["requested"] == cap + 1
    assert errors[0]["context"]["available"] == cap


@pytest.mark.parametrize("board_id", STANDARD_BOARDS)
def test_the_joint_pin_pool_is_the_real_ceiling_for_a_mixed_request(board_id):
    """Neither class's own capacity decides a mixed request — the union does.

    The two board topologies differ, and the refusal has to be right on both:

      DevKit    GPIO32/33 are ADC1 AND output-capable, so the analog and
                digital pools OVERLAP and the shortage spans both classes.
      FireBeetle  every ADC1 pin is input-only, so the pools are DISJOINT and
                the shortage is confined to whichever class actually ran out.

    Reporting the whole request on the FireBeetle would be as untrue as
    reporting one class on the DevKit.
    """
    analog_pool = usable_pin_pool(board_id, ("adc_input",))
    digital_pool = usable_pin_pool(board_id, ("digital_input",))
    pool = len(analog_pool | digital_pool)
    analog_cap = len(analog_pool)
    overlapping = bool(analog_pool & digital_pool)

    result = plan(board_id, requests=(many(SOIL, analog_cap, "s")
                                      + many(FLOAT, pool - analog_cap, "f")))
    assert len(set(gpios_of(result))) == pool

    errors = refuse(board_id, requests=(many(SOIL, analog_cap, "s")
                                        + many(FLOAT, pool - analog_cap + 1,
                                               "f")))
    assert codes(errors) == {err.RESOURCE_EXHAUSTED}
    context = errors[0]["context"]
    assert context["requested"] > context["available"]
    assert len(context["candidate_gpios"]) == context["available"]

    if overlapping:
        assert set(context["resources"]) == {"adc_input", "digital_input"}
        assert context["requested"] == pool + 1
        assert context["available"] == pool
    else:
        # Minimal and precise: only the class that ran out is named.
        assert set(context["resources"]) == {"digital_input"}
        assert context["available"] == len(digital_pool)


@pytest.mark.parametrize("board_id", STANDARD_BOARDS)
def test_an_exhaustion_never_claims_room_for_what_it_refused(board_id):
    """The misleading half of the same defect.

    ``requested`` and ``available`` are rendered to the user verbatim. Before
    this pass, a joint-capacity refusal reported the counts of ONE class — "it
    has room for 6, and 5 were asked for" — which is a sentence that tells
    somebody their request should have worked.
    """
    pool = len(usable_pin_pool(board_id, ("adc_input", "digital_input")))
    analog_cap = capacity(board_id, "adc_input")
    for extra in range(1, 4):
        errors = refuse(board_id, requests=(
            many(SOIL, analog_cap, "s")
            + many(FLOAT, pool - analog_cap + extra, "f")))
        context = errors[0]["context"]
        assert context["requested"] > context["available"]
        assert len(context["candidate_gpios"]) == context["available"]


# ═══════════════════════════════════════════════════════════════
# 4. Absurd requests fail fast
# ═══════════════════════════════════════════════════════════════


ABSURD = (
    ("100 soil", lambda: many(SOIL, 100, "s")),
    ("100 float", lambda: many(FLOAT, 100, "f")),
    ("100 DS18B20", lambda: many(DS18B20, 100, "d")),
    ("mixed 100", lambda: (many(SOIL, 34, "s") + many(FLOAT, 33, "f")
                           + many(DS18B20, 33, "d"))),
    ("1000 mixed", lambda: (many(SOIL, 334, "s") + many(FLOAT, 333, "f")
                            + many(DS18B20, 333, "d"))),
)


@pytest.mark.parametrize("label,build", ABSURD, ids=[a[0] for a in ABSURD])
def test_an_obviously_impossible_request_is_refused_structurally(label, build):
    errors = refuse(requests=build())
    assert codes(errors) == {err.RESOURCE_EXHAUSTED}
    context = errors[0]["context"]
    assert context["requested"] > context["available"]


@pytest.mark.parametrize("label,build", ABSURD, ids=[a[0] for a in ABSURD])
def test_an_obviously_impossible_request_is_refused_quickly(label, build):
    """A complexity guard, not a benchmark.

    The bound is deliberately loose — two seconds against a measured worst case
    under twenty milliseconds — because the failure it exists to catch is
    combinatorial explosion, which arrives in orders of magnitude, not
    percentages. A tighter bound would only buy flaky CI.
    """
    requests = build()
    started = time.perf_counter()
    refuse(requests=requests)
    assert time.perf_counter() - started < 2.0


def test_a_request_larger_than_any_board_is_refused_by_counting():
    """Ten thousand devices must not buy ten thousand squared comparisons."""
    requests = many(SOIL, 6000, "s") + many(FLOAT, 6000, "f")
    started = time.perf_counter()
    errors = refuse(requests=requests)
    assert time.perf_counter() - started < 2.0
    assert codes(errors) == {err.RESOURCE_EXHAUSTED}
    assert errors[0]["context"]["requested"] == 12000


def test_a_dense_request_at_exact_capacity_is_planned_quickly():
    """The adversarial shape: maximum overlap between candidate sets, with
    exactly one global solution class."""
    for board_id in STANDARD_BOARDS:
        pool = len(usable_pin_pool(board_id, ("adc_input", "digital_input")))
        analog_cap = capacity(board_id, "adc_input")
        requests = (many(SOIL, analog_cap, "s")
                    + many(FLOAT, pool - analog_cap, "f"))
        started = time.perf_counter()
        plan(board_id, requests=requests)
        assert time.perf_counter() - started < 2.0


# ═══════════════════════════════════════════════════════════════
# 5. Determinism torture
# ═══════════════════════════════════════════════════════════════


def _complex_requests():
    analog_cap = capacity("bp_devkit30", "adc_input")
    return {
        "maximal-mixed": (many(SOIL, analog_cap, "s") + many(FLOAT, 8, "f")
                          + many(DS18B20, 4, "d")
                          + [detected("air", BME280), visual("lux", BH1750)]),
        "analog-saturated": many(SOIL, analog_cap, "s"),
        "onewire-heavy": many(DS18B20, 10, "d") + [detected("air", BME280)],
        "digital-heavy": many(FLOAT, 12, "f") + many(SOIL, 2, "s"),
        "exact-capacity": (
            many(SOIL, analog_cap, "s")
            + many(FLOAT,
                   len(usable_pin_pool(
                       "bp_devkit30", ("adc_input", "digital_input")))
                   - analog_cap, "f")),
    }


@pytest.mark.parametrize("label", sorted(_complex_requests()))
def test_one_hundred_runs_of_a_complex_request_never_diverge(label):
    requests = _complex_requests()[label]
    first = serialize_canonical(plan(requests=requests))
    for _ in range(99):
        assert serialize_canonical(plan(requests=requests)) == first


@pytest.mark.parametrize("label", sorted(_complex_requests()))
def test_a_complex_request_is_immune_to_the_order_it_arrives_in(label):
    """Order is not meaning. ``instance_key`` is the documented tie-break, and
    the array index is not one."""
    requests = _complex_requests()[label]
    canonical = serialize_canonical(plan(requests=requests))
    assert serialize_canonical(
        plan(requests=list(reversed(requests)))) == canonical

    rotated = requests[3:] + requests[:3]
    assert serialize_canonical(plan(requests=rotated)) == canonical


def _pin_by_key(plan_doc, instance_key):
    device = next(entry for entry in plan_doc["devices"]
                  if entry["instance_key"] == instance_key)
    return plan_doc["config_devices"][device["device_id"]]["pin"]


def test_display_order_can_never_reach_a_pin():
    """The user-facing guarantee. Two clients that hold the same hardware get
    the same wiring however their lists happen to be sorted."""
    first = plan(requests=[visual("aaa", SOIL), visual("bbb", SOIL)])
    flipped = plan(requests=[visual("bbb", SOIL), visual("aaa", SOIL)])
    assert serialize_canonical(first) == serialize_canonical(flipped)
    assert _pin_by_key(first, "aaa") == _pin_by_key(flipped, "aaa")


def test_instance_key_ordering_is_the_documented_tie_break():
    """Renaming an instance MAY move its pin, and that is stated: a client
    that wants a particular probe on the board's preferred pin controls it by
    naming the instance. Position in the request array does not."""
    first = plan(requests=[visual("aaa", SOIL), visual("zzz", SOIL)])
    renamed = plan(requests=[visual("aaa", SOIL), visual("bbb", SOIL)])
    assert _pin_by_key(first, "aaa") == _pin_by_key(renamed, "aaa")
    assert _pin_by_key(first, "zzz") == _pin_by_key(renamed, "bbb")

    # The lower key takes the board's first-preference analog pin, whichever
    # order the two arrived in.
    preferred = profile("bp_devkit30")["preferred_resources"]["analog"][0]
    assert _pin_by_key(first, "aaa") == preferred


# ═══════════════════════════════════════════════════════════════
# 6. Duplicate instances stay distinct
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize("recipe_id,count", [
    (SOIL, 2), (SOIL, 3), (SOIL, 6),
    (DS18B20, 2), (DS18B20, 4), (FLOAT, 5),
])
def test_repeated_instances_of_one_recipe_never_merge(recipe_id, count):
    result = plan(requests=many(recipe_id, count, "x"))
    assert len(result["devices"]) == count
    assert len({d["device_id"] for d in result["devices"]}) == count
    assert len({d["instance_key"] for d in result["devices"]}) == count
    assert len(result["config_devices"]) == count
    assert len(result["config_intervals"]) == count
    assert len(set(gpios_of(result))) == count


def test_two_requests_sharing_an_instance_key_are_refused_not_merged():
    errors = refuse(requests=[visual("same", SOIL), visual("same", DS18B20)])
    assert codes(errors) == {err.DUPLICATE_INSTANCE_KEY}
    assert errors[0]["context"]["instance_key"] == "same"


def test_many_duplicate_instance_keys_are_each_reported_once():
    requests = [visual("a", SOIL), visual("a", SOIL), visual("a", SOIL),
                visual("b", FLOAT), visual("b", FLOAT), visual("c", SOIL)]
    errors = refuse(requests=requests)
    assert codes(errors) == {err.DUPLICATE_INSTANCE_KEY}
    assert [e["context"]["instance_key"] for e in errors] == ["a", "b"]


# ═══════════════════════════════════════════════════════════════
# 7. Compatibility, symmetrically
# ═══════════════════════════════════════════════════════════════


STANDARD_RECIPE_IDS = tuple(
    r["recipe_id"] for r in SENSOR_RECIPES
    if r["support_level"] == recipe_model.STANDARD
)


def test_the_pairwise_compatibility_matrix_is_symmetric():
    """Only the pH recipe declares the conductivity conflict, so asking in the
    other order has to find it too — otherwise the refusal a user gets depends
    on which sensor they happened to tick first."""
    asymmetric = []
    for left, right in itertools.permutations(STANDARD_RECIPE_IDS, 2):
        forward = plan_or_refusal(
            "bp_devkit30", [request_for("a", left), request_for("b", right)])
        backward = plan_or_refusal(
            "bp_devkit30", [request_for("a", right), request_for("b", left)])
        forward_codes = codes(forward[1]) if forward[1] else set()
        backward_codes = codes(backward[1]) if backward[1] else set()
        if forward_codes != backward_codes:
            asymmetric.append((left, right, forward_codes, backward_codes))
    assert asymmetric == []


@pytest.mark.parametrize("ec_recipe", [EC_BUDGET, EC_BNC])
def test_ph_and_ec_conflict_in_both_orders(ec_recipe):
    for first, second in ((PH, ec_recipe), (ec_recipe, PH)):
        errors = refuse(requests=[request_for("a", first),
                                  request_for("b", second)])
        assert err.RECIPE_COMPATIBILITY_CONFLICT in codes(errors)


@pytest.mark.parametrize("ec_recipe", [EC_BUDGET, EC_BNC])
@pytest.mark.parametrize("bystander", [SOIL, FLOAT, DS18B20, BH1750])
def test_an_unrelated_third_device_never_masks_the_conflict(ec_recipe,
                                                            bystander):
    """A conflict buried in a larger request is still the thing the user has to
    act on."""
    errors = refuse(requests=[request_for("ph", PH),
                              request_for("ec", ec_recipe),
                              request_for("other", bystander)])
    conflicts = [e for e in errors
                 if e["code"] == err.RECIPE_COMPATIBILITY_CONFLICT]
    assert len(conflicts) == 1
    assert set(conflicts[0]["context"]["instances"]) == {"ph", "ec"}


def test_two_i2c_modules_at_one_address_are_refused_rather_than_strapped():
    """Standard Mode leaves every address-select terminal alone, so both really
    do answer at their default."""
    errors = refuse(requests=[detected("air1", BME280),
                              detected("air2", BME280)])
    assert err.I2C_ADDRESS_CONFLICT in codes(errors)
    assert errors[0]["context"]["instances"] == ["air1", "air2"]


# ═══════════════════════════════════════════════════════════════
# 8. Provenance
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize("recipe_id", [r["recipe_id"] for r in SENSOR_RECIPES])
@pytest.mark.parametrize("method", list(recipe_model.MATCH_METHODS))
def test_every_recipe_against_every_match_method(recipe_id, method):
    """Acceptance is decided by the catalog and the hub's own discovery, and
    the answer must never be an exception."""
    recipe = recipe_by_id(recipe_id)
    if method == "exact_reference" and not recipe["reference_hardware"]:
        pytest.skip("recipe declares no reference hardware")
    if method == "visual_match" and recipe["identification"] is None:
        pytest.skip("recipe declares no visual profile")

    request = request_for("only", recipe_id, method)
    result, errors = plan_or_refusal("bp_devkit30", [request])

    offered = method in recipe["match_methods"]
    standard = recipe["support_level"] == recipe_model.STANDARD
    detectable = recipe["device_type"] in {"bme280"}

    if method == "custom":
        assert result is None
        assert err.CUSTOM_HARDWARE_REQUIRES_PRO in codes(errors)
    elif not offered or not standard:
        assert result is None, f"{recipe_id}/{method} should not have planned"
    elif method == "auto_detected" and not detectable:
        assert result is None
        assert err.INVALID_MATCH_PROVENANCE in codes(errors)
    else:
        assert result is not None, (
            f"{recipe_id}/{method} refused: "
            f"{codes(errors) if errors else ''}")


def test_a_forged_auto_detection_is_refused_without_hub_evidence():
    """Client-provided auto-detection is not authority, however convincing the
    chip id attached to it looks."""
    for recipe_id in (BME280, BMP280):
        errors = refuse(requests=[detected("air", recipe_id)],
                        discovered=NOTHING_DISCOVERED)
        assert codes(errors) & {err.INVALID_MATCH_PROVENANCE,
                                err.DETECTED_ONLY_NOT_DETECTED}


def test_a_detected_only_recipe_is_never_planned_from_a_manual_pick():
    errors = refuse(requests=[reference("air", BMP280)],
                    discovered=NOTHING_DISCOVERED)
    assert err.DETECTED_ONLY_NOT_DETECTED in codes(errors)


def test_a_detected_only_recipe_plans_when_the_node_really_found_it():
    result = plan(requests=[detected("air", BMP280)],
                  discovered={"i2c": ["bmp280"], "onewire": {}})
    assert result["devices"][0]["recipe_id"] == BMP280


@pytest.mark.parametrize("claim", [
    {"manufacturer": "Nope", "model": "Nope"},
    {"manufacturer": "DFRobot", "model": "not-a-real-model"},
    {"manufacturer": "", "model": ""},
    {},
])
def test_a_reference_claim_that_is_not_in_the_recipe_is_refused(claim):
    request = reference("soil", SOIL)
    request["match_provenance"]["reference"] = claim
    errors = refuse(requests=[request])
    assert err.INVALID_MATCH_PROVENANCE in codes(errors)


def test_reference_matching_is_not_loosened_by_case_or_whitespace():
    """A near-miss is a different product, and Standard Mode does not guess."""
    recipe = recipe_by_id(SOIL)
    entry = recipe["reference_hardware"][0]
    for manufacturer, model in (
        (entry["manufacturer"].upper(), entry["model"]),
        (entry["manufacturer"].lower(), entry["model"]),
        (entry["manufacturer"], f" {entry['model']} "),
        (f"{entry['manufacturer']} ", entry["model"]),
    ):
        request = reference("soil", SOIL)
        request["match_provenance"]["reference"] = {
            "manufacturer": manufacturer, "model": model}
        result, errors = plan_or_refusal("bp_devkit30", [request])
        if (manufacturer, model) == (entry["manufacturer"], entry["model"]):
            continue
        assert result is None
        assert err.INVALID_MATCH_PROVENANCE in codes(errors)


@pytest.mark.parametrize("visual_profile", ["", "not-a-profile", None])
def test_a_visual_profile_that_is_not_the_recipes_own_is_refused(
    visual_profile,
):
    request = visual("soil", SOIL)
    request["match_provenance"]["visual_profile"] = visual_profile
    errors = refuse(requests=[request])
    assert err.INVALID_MATCH_PROVENANCE in codes(errors)


@pytest.mark.parametrize("method", ["", "AUTO_DETECTED", "reported", None,
                                    "exact-reference", 7])
def test_an_unknown_match_method_is_refused_not_guessed(method):
    request = visual("soil", SOIL)
    request["match_provenance"] = {"match_method": method}
    errors = refuse(requests=[request])
    assert err.INVALID_MATCH_PROVENANCE in codes(errors)


def test_custom_hardware_is_refused_for_every_recipe_that_offers_it():
    for recipe in SENSOR_RECIPES:
        if recipe_model.CUSTOM not in recipe["match_methods"]:
            continue
        errors = refuse(requests=[custom("only", recipe["recipe_id"])])
        assert err.CUSTOM_HARDWARE_REQUIRES_PRO in codes(errors)


# ═══════════════════════════════════════════════════════════════
# 9. Recipe versions
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize("recipe_id", STANDARD_RECIPE_IDS)
def test_only_the_catalogs_own_recipe_version_plans(recipe_id):
    """A version bump is a claim that a stored match may no longer describe
    what is installed. Silently planning the new one spends that signal."""
    current = recipe_by_id(recipe_id)["recipe_version"]
    for version in (current - 1, current + 1, 0, -1, 99, 2**31, 2**63):
        if version == current:
            continue
        request = {**request_for("only", recipe_id), "recipe_version": version}
        result, errors = plan_or_refusal("bp_devkit30", [request])
        assert result is None, f"{recipe_id} planned at version {version}"
        assert err.RECIPE_VERSION_MISMATCH in codes(errors)
        assert errors[0]["context"]["catalog_version"] == current


def test_an_unknown_recipe_id_is_refused():
    for recipe_id in ("", "nope", "soil_capacitive_v12", None, 42):
        request = {**request_for("only", SOIL), "recipe_id": recipe_id}
        errors = refuse(requests=[request])
        assert err.UNKNOWN_RECIPE in codes(errors)


def test_a_pro_recipe_is_not_plannable_in_standard_mode():
    errors = refuse(requests=[custom("ec", EC_PRO)])
    assert codes(errors) & {err.RECIPE_NOT_STANDARD_SUPPORTED,
                            err.CUSTOM_HARDWARE_REQUIRES_PRO}


# ═══════════════════════════════════════════════════════════════
# 10. Operational settings
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize("interval", [5, 6, 30, 60, 300, 3600, 86400,
                                      MAX_INTERVAL])
def test_a_valid_interval_is_carried_into_the_config(interval):
    """The wired floor is 5s and the ceiling is what the node can schedule."""
    request = {**visual("soil", SOIL),
               "operational_settings": {"interval_seconds": interval}}
    result = plan(requests=[request])
    assert result["config_intervals"]["soil_1"] == interval


@pytest.mark.parametrize("interval", [0, -1, -3600, 1, 2, 4, "30", 30.5, None,
                                      True, False, [], {},
                                      MAX_INTERVAL + 1, 2**31, 2**63])
def test_an_invalid_interval_is_refused_structurally(interval):
    """Above MAX_INTERVAL the node's `sec * 1000UL` wraps in a uint32 and the
    device is read far MORE often than asked for — silently. A config the node
    would misread must never leave the hub."""
    request = {**visual("soil", SOIL),
               "operational_settings": {"interval_seconds": interval}}
    result, errors = plan_or_refusal("bp_devkit30", [request])
    assert result is None, f"interval {interval!r} was accepted"
    assert err.INVALID_OPERATIONAL_SETTING in codes(errors)


@pytest.mark.parametrize("interval", [300, 3600, 86400])
def test_a_battery_node_holds_a_higher_interval_floor(interval):
    request = {**visual("soil", SOIL),
               "operational_settings": {"interval_seconds": interval}}
    assert plan(requests=[request], power_policy="battery")


@pytest.mark.parametrize("interval", [5, 30, 299])
def test_a_battery_node_refuses_a_wired_interval(interval):
    request = {**visual("soil", SOIL),
               "operational_settings": {"interval_seconds": interval}}
    result, errors = plan_or_refusal("bp_devkit30", [request],
                                     power_policy="battery")
    assert result is None
    assert err.INVALID_OPERATIONAL_SETTING in codes(errors)


@pytest.mark.parametrize("key", ["pin", "gpio", "recipe_id", "device_id",
                                 "board_profile_id", "type", "unknown"])
def test_an_operational_setting_can_never_reach_a_pin(key):
    """The closed list is the guard: a setting that could name a pin would be
    a second electrical authority wearing an operational hat."""
    request = {**visual("soil", SOIL), "operational_settings": {key: 34}}
    errors = refuse(requests=[request])
    assert err.INVALID_OPERATIONAL_SETTING in codes(errors)
    assert errors[0]["context"]["setting"] == key


def test_the_default_interval_is_used_when_none_is_given():
    result = plan(requests=[visual("soil", SOIL)])
    assert result["config_intervals"]["soil_1"] == 30


# ═══════════════════════════════════════════════════════════════
# 11. Fingerprint
# ═══════════════════════════════════════════════════════════════


def _fingerprint(board="bp_devkit30", **kwargs):
    return plan_fingerprint(plan(board, **kwargs))


def test_changing_only_the_interval_leaves_the_wiring_fingerprint_alone():
    """The interval step runs AFTER the wiring guide. A fingerprint that moved
    here would send the user back to re-review a diagram that had not."""
    base = [visual("soil", SOIL), visual("level", FLOAT),
            detected("air", BME280)]
    first = _fingerprint(requests=base)
    for interval in (5, 30, 60, 3600, 86400):
        changed = [{**entry,
                    "operational_settings": {"interval_seconds": interval}}
                   for entry in base]
        assert _fingerprint(requests=changed) == first


def test_changing_the_physical_device_set_changes_the_fingerprint():
    base = [visual("soil", SOIL)]
    assert _fingerprint(requests=base) != _fingerprint(
        requests=base + [visual("level", FLOAT)])
    assert _fingerprint(requests=base) != _fingerprint(
        requests=[visual("soil", SOIL), visual("soil2", SOIL)])


def test_changing_the_board_changes_the_fingerprint():
    requests = [visual("soil", SOIL), visual("level", FLOAT)]
    prints = {board_id: _fingerprint(board_id, requests=requests)
              for board_id in STANDARD_BOARDS}
    assert len(set(prints.values())) == len(prints)


def test_changing_the_shared_net_topology_changes_the_fingerprint():
    """One powered sensor needs no branch; two on a one-hole rail do."""
    one = _fingerprint(requests=[visual("soil", SOIL)])
    two = _fingerprint(requests=[visual("soil", SOIL), visual("soil2", SOIL)])
    assert one != two


def test_device_order_alone_never_changes_the_fingerprint():
    requests = [visual("soil", SOIL), visual("level", FLOAT),
                detected("air", BME280), visual("probe", DS18B20)]
    first = _fingerprint(requests=requests)
    assert _fingerprint(requests=list(reversed(requests))) == first
    assert _fingerprint(requests=requests[2:] + requests[:2]) == first


def test_adding_and_removing_a_device_returns_the_original_fingerprint():
    """Canonicalisation: the plan for a node is a function of the node, not of
    the route taken to it."""
    base = [visual("soil", SOIL), visual("probe", DS18B20)]
    original = _fingerprint(requests=base)

    grown = plan(requests=base + [visual("level", FLOAT)])
    assert plan_fingerprint(grown) != original

    shrunk = plan(requests=base, previous_plan=grown)
    assert plan_fingerprint(shrunk) == original


# ═══════════════════════════════════════════════════════════════
# 12. Preserve-existing
# ═══════════════════════════════════════════════════════════════


def test_replanning_an_unchanged_node_is_a_byte_identical_no_op():
    requests = [visual("soil", SOIL), visual("probe", DS18B20),
                visual("level", FLOAT), detected("air", BME280)]
    installed = plan(requests=requests)
    again = plan(requests=requests, previous_plan=installed)
    assert serialize_canonical(again) == serialize_canonical(installed)


def test_adding_a_sensor_never_moves_the_ones_already_wired_up():
    """A wire that exists is a fixed point. Reshuffling it would tell someone
    their existing wiring is wrong."""
    base = [visual("soil", SOIL), visual("probe", DS18B20),
            visual("level", FLOAT)]
    installed = plan(requests=base)
    before = {device["device_id"]: installed["config_devices"][
        device["device_id"]]["pin"] for device in installed["devices"]}

    for addition in ([visual("lux", BH1750)], [visual("soil2", SOIL)],
                     [visual("probe2", DS18B20)], [visual("level2", FLOAT)]):
        grown = plan(requests=base + addition, previous_plan=installed)
        for device in grown["devices"]:
            if device["device_id"] in before:
                assert grown["config_devices"][device["device_id"]]["pin"] == (
                    before[device["device_id"]]), (
                    f"{device['device_id']} moved when {addition[0]['instance_key']}"
                    f" was added")


def test_a_removed_sensor_releases_its_pin_with_no_ghost_reservation():
    base = many(SOIL, capacity("bp_devkit30", "adc_input"), "s")
    installed = plan(requests=base)
    freed = installed["config_devices"]["soil_1"]["pin"]

    # Drop one analog probe, ask for a different one: the pin must come back.
    replanned = plan(requests=base[1:] + [visual("newsoil", SOIL)],
                     previous_plan=installed)
    assert freed in gpios_of(replanned)
    assert len(set(gpios_of(replanned))) == len(base)


def test_device_ids_survive_an_addition_but_not_a_replacement():
    base = [visual("soil", SOIL), visual("probe", DS18B20)]
    installed = plan(requests=base)
    ids = {d["instance_key"]: d["device_id"] for d in installed["devices"]}

    grown = plan(requests=base + [visual("level", FLOAT)],
                 previous_plan=installed)
    for device in grown["devices"]:
        if device["instance_key"] in ids:
            assert device["device_id"] == ids[device["instance_key"]]

    # Same slot, different hardware: inheriting the id would attach the new
    # probe's readings to the old probe's history.
    replaced = plan(requests=[visual("soil", FLOAT), visual("probe", DS18B20)],
                    previous_plan=installed)
    slot = next(d for d in replaced["devices"] if d["instance_key"] == "soil")
    assert slot["device_id"] != ids["soil"]


def test_a_preserved_allocation_is_reserved_rather_than_merely_preferred():
    """The documented contract. Near saturation this means a new sensor that
    would need an installed one to move is refused, not granted by displacing
    a wire that physically exists."""
    cap = capacity("bp_devkit30", "adc_input")
    installed = plan(requests=many(SOIL, cap, "s"))
    errors = refuse(requests=many(SOIL, cap, "s") + [visual("extra", SOIL)],
                    previous_plan=installed)
    assert codes(errors) == {err.RESOURCE_EXHAUSTED}


def test_a_previous_plan_for_different_hardware_is_ignored_safely():
    """A stale plan is a hint, never an instruction."""
    installed = plan(requests=[visual("soil", SOIL)])
    result = plan("bp_firebeetle", requests=[visual("soil", SOIL)],
                  previous_plan=installed)
    fresh = plan("bp_firebeetle", requests=[visual("soil", SOIL)])
    assert serialize_canonical(result) == serialize_canonical(fresh)


def test_a_previous_plan_naming_pins_this_board_lacks_is_ignored():
    installed = plan(requests=many(SOIL, 3, "s"))
    for device in installed["devices"]:
        for entry in device["resolved_terminals"]:
            if entry["target"]["kind"] == "gpio":
                entry["target"]["gpio"] = 6  # SPI flash: never offerable
    result = plan(requests=many(SOIL, 3, "s"), previous_plan=installed)
    assert 6 not in gpios_of(result)


def test_a_corrupt_previous_plan_never_produces_a_double_allocation():
    """Two installed devices cannot legitimately hold one pin, so a duplicate
    means the stored plan no longer describes reality."""
    installed = plan(requests=many(SOIL, 3, "s"))
    shared = installed["devices"][0]["resolved_terminals"]
    target = next(e for e in shared if e["target"]["kind"] == "gpio")
    for device in installed["devices"]:
        for entry in device["resolved_terminals"]:
            if entry["target"]["kind"] == "gpio":
                entry["target"]["gpio"] = target["target"]["gpio"]

    result = plan(requests=many(SOIL, 3, "s"), previous_plan=installed)
    allocated = gpios_of(result)
    assert len(allocated) == len(set(allocated)) == 3


# ═══════════════════════════════════════════════════════════════
# 13. Board guardrails
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize("count", [1, 2, 5])
def test_the_camera_board_refuses_every_guided_request(count):
    """Resource-rich-looking requests must not bypass board eligibility."""
    for requests in (many(SOIL, count, "s"), many(FLOAT, count, "f"),
                     [detected("air", BME280)], many(DS18B20, count, "d")):
        errors = refuse(CAMERA_BOARD, requests=requests)
        assert codes(errors) == {err.BOARD_NOT_STANDARD_PLANNABLE}
        assert errors[0]["context"]["reason"] == "board_resources_reserved"


@pytest.mark.parametrize("source", ["unknown", "", None, "guessed",
                                    "discovery", "reported ", "REPORTED"])
def test_an_untrusted_board_identity_never_plans(source):
    """A legacy row still carries the id the old guessing path wrote."""
    errors = refuse(requests=[visual("soil", SOIL)], source=source)
    assert codes(errors) == {err.BOARD_IDENTITY_REQUIRED}


@pytest.mark.parametrize("source", ["reported", "manual"])
def test_a_trusted_board_identity_plans(source):
    assert plan(requests=[visual("soil", SOIL)], source=source)


def test_an_unknown_board_profile_id_is_refused():
    for board_id in ("bp_nope", "", "bp_devkit30 ", None):
        result, errors = plan_or_refusal(board_id, [visual("soil", SOIL)])
        assert result is None
        assert codes(errors) == {err.BOARD_IDENTITY_REQUIRED}


def test_devkit38_never_emits_a_flash_pin_even_under_saturation():
    """GPIO6-11 wire the SPI flash the chip executes from. They are right there
    on the header, and touching one halts the node."""
    flash = {6, 7, 8, 9, 10, 11}
    for kind, cap in (("adc_input", capacity("bp_devkit38", "adc_input")),
                      ("digital_input", capacity("bp_devkit38",
                                                 "digital_input")),
                      ("onewire_bus", capacity("bp_devkit38", "onewire_bus"))):
        for count in range(1, cap + 1):
            result = plan("bp_devkit38",
                          requests=many(KIND_RECIPE[kind], count, "x"))
            assert not (set(gpios_of(result)) & flash)

    # And past capacity it refuses rather than reaching for them.
    errors = refuse("bp_devkit38", requests=many(FLOAT, 40, "f"))
    assert codes(errors) == {err.RESOURCE_EXHAUSTED}
    assert not (set(errors[0]["context"]["candidate_gpios"]) & flash)


def test_firebeetle_only_ever_emits_pins_the_header_brings_out():
    """The historical false-exposure bug: the old profile offered GPIO32/33,
    which this board does not break out, and the old pinout wired EC to one."""
    exposed = {pin["gpio"] for pin in profile("bp_firebeetle")["pins"]}
    assert 32 not in exposed and 33 not in exposed

    for kind in KIND_RECIPE:
        cap = capacity("bp_firebeetle", kind)
        for count in range(1, cap + 1):
            result = plan("bp_firebeetle",
                          requests=many(KIND_RECIPE[kind], count, "x"))
            assert set(gpios_of(result)) <= exposed


def test_no_plan_on_any_board_ever_emits_an_adc2_pin_for_analog():
    """ADC2 shares its hardware with the Wi-Fi radio, which on a NodeGarden
    node is always up. A hard regression property."""
    for board_id in STANDARD_BOARDS:
        pin_map = as_map(profile(board_id)["pins"])
        cap = capacity(board_id, "adc_input")
        for analog_recipe in (SOIL, PH, EC_BUDGET, EC_BNC):
            for count in range(1, cap + 1):
                result = plan(board_id,
                              requests=many(analog_recipe, count, "a"))
                for device in result["devices"]:
                    gpio = result["config_devices"][device["device_id"]]["pin"]
                    assert pin_map[str(gpio)]["adc"] == "adc1", (
                        f"{board_id}: GPIO{gpio} is an ADC2 channel")


@pytest.mark.parametrize("facts", [
    {}, {"has_psram": True}, {"has_psram": False},
    {"has_microsd": True}, {"has_microsd": False},
    {"has_camera": True}, {"has_microsd": True, "has_psram": True},
])
def test_runtime_facts_decide_conditional_restrictions_not_the_client(facts):
    """An unresolved conditional counts as active: "we could not tell whether
    the SD card owns this pin" must not read as "it is free"."""
    for board_id in STANDARD_BOARDS:
        result, _errors = plan_or_refusal(
            board_id, many(SOIL, 2, "s"), runtime_facts=facts)
        if result is None:
            continue
        pin_map = as_map(profile(board_id)["pins"])
        for gpio in gpios_of(result):
            assert board_model.is_standard_available(pin_map[str(gpio)], facts)


# ═══════════════════════════════════════════════════════════════
# 14. Everything at once
# ═══════════════════════════════════════════════════════════════


def test_every_standard_recipe_at_once_refuses_only_for_stated_reasons():
    """Either a plan, or refusals that name the conflicting pair. Never an
    exception, and never a silently dropped device."""
    requests = [request_for(f"one-{recipe_id[:6]}", recipe_id)
                for recipe_id in STANDARD_RECIPE_IDS]
    result, errors = plan_or_refusal("bp_devkit30", requests)
    if result is not None:
        assert len(result["devices"]) == len(requests)
    else:
        assert codes(errors) <= {err.RECIPE_COMPATIBILITY_CONFLICT,
                                 err.I2C_ADDRESS_CONFLICT,
                                 err.RESOURCE_EXHAUSTED}


def test_every_standard_recipe_twice_refuses_only_for_stated_reasons():
    requests = [request_for(f"{index}-{recipe_id[:6]}", recipe_id)
                for recipe_id in STANDARD_RECIPE_IDS
                for index in (1, 2)]
    result, errors = plan_or_refusal("bp_devkit30", requests)
    if result is not None:
        assert len(result["devices"]) == len(requests)
    else:
        assert codes(errors) <= {err.RECIPE_COMPATIBILITY_CONFLICT,
                                 err.I2C_ADDRESS_CONFLICT,
                                 err.RESOURCE_EXHAUSTED}


def test_a_request_with_several_different_defects_reports_all_of_them():
    """Deterministic, and not truncated to whichever arrived first."""
    requests = [
        {**visual("bad-version", SOIL), "recipe_version": 99},
        {**visual("bad-recipe", SOIL), "recipe_id": "no_such_recipe"},
        custom("custom", SOIL),
        {**visual("bad-setting", SOIL),
         "operational_settings": {"interval_seconds": 0}},
    ]
    errors = refuse(requests=requests)
    assert codes(errors) == {err.RECIPE_VERSION_MISMATCH, err.UNKNOWN_RECIPE,
                             err.CUSTOM_HARDWARE_REQUIRES_PRO,
                             err.INVALID_OPERATIONAL_SETTING}
    assert errors == refuse(requests=list(reversed(requests)))


def test_an_empty_request_is_refused_with_a_next_step():
    errors = refuse(requests=[])
    assert codes(errors) == {err.EMPTY_PLAN_REQUEST}


# ═══════════════════════════════════════════════════════════════
# 15. Shared power at maximum fanout
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize("count", [1, 2, 3, 5, 10, 20])
def test_shared_power_states_its_branch_honestly_at_every_fanout(count):
    """A rail is electrically shareable; what is finite is holes in the header.
    The plan must not draw twenty wires into one hole."""
    board_id = "bp_devkit30"
    cap = capacity(board_id, "digital_input")
    if count > cap:
        pytest.skip("beyond this board's digital capacity")

    # Float switches take ground but no supply, so mix in analog probes to
    # drive the 3V3 fanout up.
    analog = min(count, capacity(board_id, "adc_input"))
    requests = many(SOIL, analog, "s") + many(FLOAT, count - analog, "f")
    result = plan(board_id, requests=requests)

    for net in result["shared_nets"]:
        rail = next(entry for entry in profile(board_id)["power_rails"]
                    if entry["rail"] == net["board_rail"])
        assert net["board_pin_count"] == rail["pin_count"]
        assert net["fanout"] == len(net["members"])
        assert net["distribution_required"] == (
            net["fanout"] > rail["pin_count"])

    if any(net["distribution_required"] for net in result["shared_nets"]):
        assert any(fact["code"] == "power_distribution_required"
                   for fact in result["planner_facts"])


def test_a_large_fanout_is_a_branch_and_never_an_exhaustion():
    """Power is not an exclusive resource, and refusing on fanout would be the
    planner inventing a limit the electrics do not have."""
    cap = capacity("bp_devkit30", "adc_input")
    result = plan(requests=many(SOIL, cap, "s"))
    power = next(net for net in result["shared_nets"]
                 if net["kind"] == "power")
    assert power["fanout"] == cap
    assert power["distribution_required"] is True


# ═══════════════════════════════════════════════════════════════
# 16. The renderer's fixtures are real planner output
# ═══════════════════════════════════════════════════════════════


def test_the_maximal_plan_fixtures_are_what_the_planner_actually_emits():
    """The WiringGuide is stressed against these in the frontend suite.

    Bound to the real planner by an artifact rather than by a description of
    one: a hand-written "large plan" would be a second, less accurate account
    of what the hub sends, and the renderer would be proven correct against
    something nobody ships.

    Regenerate with:
      .venv/bin/python -c "import sys; sys.path.insert(0,'tests'); \
        import wiring_stress_support as s, json; \
        from nodegarden.wiring.model import plan_fingerprint; \
        print(json.dumps({n: {**s.plan_or_refusal(b, r)[0], \
          'plan_fingerprint': plan_fingerprint(s.plan_or_refusal(b, r)[0])} \
          for n, (b, r) in sorted(s.maximal_plan_specs().items())}, \
          indent=2, sort_keys=True))"
    """
    import json
    from pathlib import Path

    from nodegarden.wiring.model import plan_fingerprint

    path = (Path(__file__).parents[2]
            / "frontend/src/api/__fixtures__/wiring-plans-maximal.json")
    stored = json.loads(path.read_text(encoding="utf-8"))

    specs = maximal_plan_specs()
    assert set(stored) == set(specs)
    for name, (board_id, requests) in specs.items():
        result = plan(board_id, requests=requests)
        expected = {**result, "plan_fingerprint": plan_fingerprint(result)}
        assert stored[name] == expected, (
            f"{name} has drifted from the planner — regenerate the fixture")


def test_the_maximal_fixtures_really_are_maximal():
    """A fixture that quietly stopped filling the board would stop stressing
    the renderer, and nothing else would notice."""
    for name, (board_id, requests) in maximal_plan_specs().items():
        result = plan(board_id, requests=requests)
        assert len(result["devices"]) == len(requests)
        if name.endswith("saturated"):
            pool = usable_pin_pool(board_id, ("adc_input", "digital_input"))
            assert set(gpios_of(result)) == pool, (
                f"{name} leaves board pins unspent")
        if name == "devkit30_onewire":
            parts = [part for device in result["devices"]
                     for part in device["external_parts"]]
            assert len(parts) == len(result["devices"]) == capacity(
                "bp_devkit30", "onewire_bus")

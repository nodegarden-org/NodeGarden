"""Deterministic case generation for the WiringPlanner stress pass.

Not a fixture library. Everything here is derived from the production
BoardProfile and SensorRecipe catalogs, because a stress suite carrying its own
copy of the hardware would be stressing the copy.

Determinism is the whole point. There is no RNG seed to record and no case that
cannot be replayed: cases are enumerated from stated combination ranges, and
each carries a ``case_id`` built from its own content. A failure prints an id
that names the request, and re-running produces the identical corpus.
"""

from __future__ import annotations

import itertools

from nodegarden.boards.catalog import BOARD_PROFILES, as_map, profile
from nodegarden.recipes.catalog import recipe_by_id
from nodegarden.wiring import errors as err
from nodegarden.wiring.planner import _candidates, plan_standard

# ── Catalog handles ────────────────────────────────────────────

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

STANDARD_BOARDS = ("bp_devkit30", "bp_devkit38", "bp_firebeetle")
CAMERA_BOARD = "bp_esp32cam"

BOSCH_DISCOVERED = {"i2c": ["bme280"], "onewire": {"ds18b20": []}}
BMP_DISCOVERED = {"i2c": ["bmp280"], "onewire": {"ds18b20": []}}
NOTHING_DISCOVERED = {"i2c": [], "onewire": {}}

# The exclusive resource kinds, and which recipe exercises each.
EXCLUSIVE_KINDS = ("adc_input", "onewire_bus", "digital_input")
KIND_RECIPE = {
    "adc_input": SOIL,
    "onewire_bus": DS18B20,
    "digital_input": FLOAT,
}


# ── Request builders ───────────────────────────────────────────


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


def request_for(instance_key, recipe_id, method="visual_match"):
    """The cheapest provenance a recipe accepts, for bulk generation."""
    recipe = recipe_by_id(recipe_id)
    if method == "auto_detected":
        return detected(instance_key, recipe_id)
    if method == "custom":
        return custom(instance_key, recipe_id)
    if method == "exact_reference" or "visual_match" not in recipe["match_methods"]:
        return reference(instance_key, recipe_id)
    return visual(instance_key, recipe_id)


def many(recipe_id, count, prefix):
    """``count`` distinct physical instances of one recipe."""
    return [request_for(f"{prefix}{index:03d}", recipe_id)
            for index in range(count)]


# ── Planner entry points ───────────────────────────────────────


def plan_or_refusal(board_id, requests, *, source="reported", **kwargs):
    """(plan, None) or (None, errors). Never raises for a planning refusal."""
    kwargs.setdefault("discovered", BOSCH_DISCOVERED)
    try:
        return plan_standard(
            node_id="n1", board_profile_id=board_id,
            board_identity_source=source, requests=requests, **kwargs,
        ), None
    except err.PlannerRefusal as refusal:
        return None, refusal.errors


_CORPUS = None


def planned_corpus():
    """Every generated case, planned once.

    Memoised because the invariants are all read off the same plans: planning
    ten thousand cases once per property instead of once per suite is the
    difference between a stress pass that gets run and one that gets skipped.
    """
    global _CORPUS
    if _CORPUS is None:
        _CORPUS = [
            (case_id, board_id, requests, kwargs)
            + plan_or_refusal(board_id, requests, **kwargs)
            for case_id, board_id, requests, kwargs in generated_cases()
        ]
    return _CORPUS


def codes(errors):
    return {entry["code"] for entry in errors}


# ── Board truth, read from the profile rather than restated ────


def capacity(board_id, kind, runtime_facts=None):
    """How many pins on this board can serve this resource kind.

    Derived from the BoardProfile every time. A hardcoded number here would be
    a fifth pin map, and the repository has been down that road.
    """
    board = profile(board_id)
    recipe = recipe_by_id(KIND_RECIPE[kind])
    requirement = next(q for q in recipe["resource_requirements"]
                       if q["kind"] == kind)
    return len(_candidates(board, as_map(board["pins"]),
                           runtime_facts or {}, kind, requirement))


def usable_pin_pool(board_id, kinds=EXCLUSIVE_KINDS, runtime_facts=None):
    """The union of every pin that could serve any of these kinds.

    The joint ceiling, and the number that actually decides a mixed request:
    the analog and digital pools overlap on the output-capable ADC1 pins, so
    neither class's own capacity is the limit when both are asked for.
    """
    board = profile(board_id)
    pin_map = as_map(board["pins"])
    pool: set[int] = set()
    for kind in kinds:
        recipe = recipe_by_id(KIND_RECIPE[kind])
        requirement = next(q for q in recipe["resource_requirements"]
                           if q["kind"] == kind)
        pool.update(_candidates(board, pin_map, runtime_facts or {},
                                kind, requirement))
    return pool


# ── The generated corpus ───────────────────────────────────────


def maximal_plan_specs():
    """The biggest valid plan each board can hold, for renderer stress.

    Derived from BoardProfile capacity rather than written down, so a board
    that gains or loses a usable pin changes what "maximal" means here instead
    of leaving a fixture describing a board that no longer exists.
    """
    devkit_analog = capacity("bp_devkit30", "adc_input")
    devkit_pool = len(usable_pin_pool(
        "bp_devkit30", ("adc_input", "digital_input")))
    firebeetle_analog = capacity("bp_firebeetle", "adc_input")
    firebeetle_pool = len(usable_pin_pool(
        "bp_firebeetle", ("adc_input", "digital_input")))

    return {
        # Every exclusive pin on the board spent, across two device families.
        "devkit30_saturated": ("bp_devkit30",
                               many(SOIL, devkit_analog, "s")
                               + many(FLOAT, devkit_pool - devkit_analog, "f")),
        # The realistic-but-large node: both I2C parts, every family present.
        "devkit30_mixed": ("bp_devkit30",
                           [detected("air", BME280), visual("lux", BH1750)]
                           + many(SOIL, devkit_analog, "s")
                           + many(DS18B20, 6, "d") + many(FLOAT, 8, "f")),
        # Maximum external-part multiplicity: one pull-up resistor per probe.
        "devkit30_onewire": ("bp_devkit30",
                             many(DS18B20, capacity("bp_devkit30",
                                                    "onewire_bus"), "d")),
        "firebeetle_saturated": ("bp_firebeetle",
                                 many(SOIL, firebeetle_analog, "s")
                                 + many(FLOAT,
                                        firebeetle_pool - firebeetle_analog,
                                        "f")),
    }


def _case_id(board_id, counts, tag):
    body = "-".join(f"{name}{count}" for name, count in sorted(counts.items())
                    if count)
    return f"{board_id}:{body or 'empty'}:{tag}"


def _preserve_cases(board_id, analog_cap, digital_cap):
    """Replanning a node whose sensors are already screwed to a wall.

    Each base configuration is planned for real, and the resulting plan is fed
    back as ``previous_plan`` under four mutations:

      unchanged  the no-op guarantee — replanning must change nothing
      add        a new sensor must allocate AROUND the existing wires
      remove     a removed sensor must release its pin, with no ghost claim
      replace    the same slot holding different hardware is a new device

    Building the previous plan from the planner rather than by hand is what
    makes this test the real replanning path; a hand-written plan would be
    testing a fixture's idea of what the planner emits.
    """
    cases = []
    grid = itertools.product(
        range(0, analog_cap + 1),
        range(0, digital_cap + 1),
        range(0, 3),
    )
    for soil, floats, ds18 in grid:
        if soil + floats + ds18 == 0:
            continue
        base = (many(SOIL, soil, "s") + many(FLOAT, floats, "f")
                + many(DS18B20, ds18, "d"))
        installed, _errors = plan_or_refusal(board_id, base)
        if installed is None:
            continue
        counts = {"s": soil, "f": floats, "d": ds18}

        cases.append((_case_id(board_id, counts, "keep[unchanged]"),
                      board_id, base, {"previous_plan": installed}))
        for recipe_id, prefix, label in ((SOIL, "s", "soil"),
                                         (FLOAT, "f", "float"),
                                         (DS18B20, "d", "ds18")):
            cases.append((
                _case_id(board_id, counts, f"keep[add-{label}]"), board_id,
                base + [request_for(f"{prefix}new", recipe_id)],
                {"previous_plan": installed}))
        cases.append((_case_id(board_id, counts, "keep[remove-first]"),
                      board_id, base[1:], {"previous_plan": installed}))
        # The slot survives, the hardware in it does not: a preserved device id
        # here would attach the new probe's readings to the old probe's history.
        replaced = [request_for(base[0]["instance_key"], FLOAT)] + base[1:]
        cases.append((_case_id(board_id, counts, "keep[replace-first]"),
                      board_id, replaced, {"previous_plan": installed}))
    return cases


def generated_cases():
    """Every generated planner case, deterministically enumerated.

    Combination families, each chosen to reach a different failure mode:

      saturation   one recipe, from nothing to well past board capacity
      mixed        analog + digital + onewire together, which is where the
                   overlapping pin pools make capacity a joint question
      i2c          the multi-output and address-conflict combinations
      provenance   every recipe against every match method
      versions     every recipe at neighbouring and absurd versions
      settings     valid and invalid operational settings
      runtime      conditional pin restrictions resolved and unresolved
    """
    cases = []

    for board_id in STANDARD_BOARDS:
        analog_cap = capacity(board_id, "adc_input")
        digital_cap = capacity(board_id, "digital_input")
        onewire_cap = capacity(board_id, "onewire_bus")

        # ── saturation: each exclusive class on its own, past its ceiling
        for kind, cap in (("adc_input", analog_cap),
                          ("digital_input", digital_cap),
                          ("onewire_bus", onewire_cap)):
            recipe_id = KIND_RECIPE[kind]
            counts = sorted({0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 20, 50,
                             cap - 1, cap, cap + 1, cap + 2})
            for count in counts:
                if count < 1:
                    continue
                requests = many(recipe_id, count, kind[:3])
                cases.append((_case_id(board_id, {kind[:3]: count}, "sat"),
                              board_id, requests, {}))

        # ── mixed: the joint-capacity surface.
        #
        # The widest family on purpose. Analog, digital and OneWire draw from
        # overlapping pools — the output-capable ADC1 pins serve all three — so
        # this is the only family where capacity is a question about the board
        # rather than about one resource class, and it is where an allocator
        # that gives up early gets caught.
        for soil, floats, ds18 in itertools.product(
            range(0, analog_cap + 2),
            range(0, digital_cap + 2),
            range(0, 8),
        ):
            if soil + floats + ds18 == 0:
                continue
            requests = (many(SOIL, soil, "s") + many(FLOAT, floats, "f")
                        + many(DS18B20, ds18, "d"))
            cases.append((
                _case_id(board_id, {"s": soil, "f": floats, "d": ds18}, "mix"),
                board_id, requests, {}))

        # ── mixed, with the analog slots spent on different recipes. The pH
        # and EC probes want the same pins soil does, and a plan that only ever
        # sees one analog recipe would not notice a pool keyed by recipe.
        for analog_recipe in (PH, EC_BUDGET, EC_BNC):
            for count, floats, ds18 in itertools.product(
                range(1, analog_cap + 2), range(0, digital_cap + 2, 3),
                range(0, 4),
            ):
                requests = (many(analog_recipe, count, "a")
                            + many(FLOAT, floats, "f")
                            + many(DS18B20, ds18, "d"))
                cases.append((
                    _case_id(board_id, {"a": count, "f": floats, "d": ds18},
                             f"analog[{analog_recipe[:8]}]"),
                    board_id, requests, {}))

        # ── i2c alongside exclusive load, including the detected-only part
        i2c_sets = (
            ("bme-detected", [detected("air", BME280)]),
            ("bh-visual", [visual("lux", BH1750)]),
            ("both-mixed", [detected("air", BME280), visual("lux", BH1750)]),
            ("both-reference",
             [reference("air", BME280), reference("lux", BH1750)]),
        )
        for (label, extra), soil, ds18 in itertools.product(
            i2c_sets, range(0, analog_cap + 2), range(0, 4),
        ):
            requests = (list(extra) + many(SOIL, soil, "s")
                        + many(DS18B20, ds18, "d"))
            cases.append((
                _case_id(board_id, {"s": soil, "d": ds18}, f"i2c[{label}]"),
                board_id, requests, {}))

        # BMP280 is detected-only: legal exactly when the node found it.
        for discovered, label in ((BMP_DISCOVERED, "bmp"),
                                  (BOSCH_DISCOVERED, "bme"),
                                  (NOTHING_DISCOVERED, "none")):
            for recipe_id in (BMP280, BME280):
                for soil in range(0, 3):
                    requests = ([detected("air", recipe_id)]
                                + many(SOIL, soil, "s"))
                    cases.append((
                        _case_id(board_id, {"s": soil},
                                 f"detect[{recipe_id[:10]}|{label}]"),
                        board_id, requests, {"discovered": discovered}))

        # ── compatibility: the pH/EC pairings, both orders
        for left, right in itertools.permutations(
            (PH, EC_BUDGET, EC_BNC, SOIL, FLOAT, DS18B20), 2,
        ):
            requests = [request_for("a", left), request_for("b", right)]
            cases.append((
                _case_id(board_id, {}, f"pair[{left[:8]}|{right[:8]}]"),
                board_id, requests, {}))

        # ── provenance: every recipe against every match method
        for recipe_id, method in itertools.product(
            (BME280, BMP280, DS18B20, PH, EC_BUDGET, EC_BNC, EC_PRO,
             BH1750, SOIL, FLOAT),
            ("auto_detected", "exact_reference", "visual_match", "custom"),
        ):
            recipe = recipe_by_id(recipe_id)
            if method == "exact_reference" and not recipe["reference_hardware"]:
                continue
            if method == "visual_match" and recipe["identification"] is None:
                continue
            requests = [request_for("only", recipe_id, method)]
            cases.append((
                _case_id(board_id, {}, f"prov[{recipe_id[:10]}|{method}]"),
                board_id, requests, {}))

        # ── recipe versions: only the catalog's own may plan
        for recipe_id in (BME280, DS18B20, PH, BH1750, SOIL, FLOAT):
            current = recipe_by_id(recipe_id)["recipe_version"]
            versions = sorted({0, current - 1, current, current + 1, 99,
                               2**31, -1})
            for version in versions:
                request = request_for("only", recipe_id)
                request = {**request, "recipe_version": version}
                cases.append((
                    _case_id(board_id, {}, f"ver[{recipe_id[:10]}|{version}]"),
                    board_id, [request], {}))

        # ── operational settings
        for value in (1, 5, 30, 60, 3600, 86400, 0, -1, 2**31, "30", 30.0,
                      None, True):
            request = {**request_for("only", SOIL),
                       "operational_settings": {"interval_seconds": value}}
            cases.append((
                _case_id(board_id, {}, f"interval[{value!r}]"),
                board_id, [request], {}))
        for key in ("pin", "gpio", "recipe_id", "unknown_setting"):
            request = {**request_for("only", SOIL),
                       "operational_settings": {key: 1}}
            cases.append((
                _case_id(board_id, {}, f"setting[{key}]"),
                board_id, [request], {}))

        # ── runtime facts resolving conditional restrictions
        for facts in ({}, {"has_psram": True}, {"has_psram": False},
                      {"has_microsd": True}, {"has_microsd": False},
                      {"has_camera": True},
                      {"has_psram": True, "has_microsd": True}):
            for soil, ds18 in itertools.product(range(0, 3), range(0, 3)):
                if soil + ds18 == 0:
                    continue
                requests = many(SOIL, soil, "s") + many(DS18B20, ds18, "d")
                tag = "runtime[" + ",".join(
                    f"{k}={v}" for k, v in sorted(facts.items())) + "]"
                cases.append((
                    _case_id(board_id, {"s": soil, "d": ds18}, tag),
                    board_id, requests, {"runtime_facts": facts}))

        # ── power policy, which the planner validates intervals against
        for policy in ("wired", "battery"):
            for soil in range(1, 4):
                cases.append((
                    _case_id(board_id, {"s": soil}, f"power[{policy}]"),
                    board_id, many(SOIL, soil, "s"), {"power_policy": policy}))

        # ── board identity sources
        for source in ("reported", "manual", "unknown", "", None):
            cases.append((
                _case_id(board_id, {"s": 1}, f"identity[{source!r}]"),
                board_id, many(SOIL, 1, "s"), {"source": source}))

        # ── preserve_existing: replan a node that is already wired up
        cases += _preserve_cases(board_id, analog_cap, digital_cap)

    # ── the board that must never plan, whatever is asked of it
    for soil, floats in itertools.product(range(0, 4), range(0, 4)):
        if soil + floats == 0:
            continue
        requests = many(SOIL, soil, "s") + many(FLOAT, floats, "f")
        cases.append((
            _case_id(CAMERA_BOARD, {"s": soil, "f": floats}, "cam"),
            CAMERA_BOARD, requests, {}))

    return cases

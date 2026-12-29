"""The P3 first-experience reference shows real planner output.

The A5 connected reference (``frontend/reference/first``) walks a person
through Guided Wiring. It has no hub, so it reads its wiring plans and
planner refusals from a fixture file. That file must be what the Hub
WiringPlanner actually emits for the same requests: a hand-written plan
would be a second electrical authority (UX W09C.10), and the reference
would be proven correct against something nobody ships.

Same binding as ``test_the_maximal_plan_fixtures_are_what_the_planner_
actually_emits`` in ``test_wiring_planner_stress.py``. Reference-only:
nothing here changes planner behaviour.

Regenerate after an intentional planner or catalog change:
  .venv/bin/python tests/test_alpha_p3_reference_plans.py --write
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from nodegarden.wiring.model import plan_fingerprint  # noqa: E402
from wiring_stress_support import (  # noqa: E402
    BH1750,
    BME280,
    BMP280,
    BMP_DISCOVERED,
    BOSCH_DISCOVERED,
    DS18B20,
    EC_BNC,
    EC_BUDGET,
    FLOAT,
    NOTHING_DISCOVERED,
    PH,
    SOIL,
    detected,
    plan_or_refusal,
    reference,
    visual,
)

FIXTURE = (Path(__file__).parents[2]
           / "frontend/reference/first/fixtures/planner-output.json")
INTERVAL = {"interval_seconds": 30}


def _req(builder, instance_key, recipe_id, interval=INTERVAL):
    """A request as the reference sends it: instance key ``recipe#n``."""
    return {**builder(instance_key, recipe_id),
            "operational_settings": dict(interval)}


MULTI = [
    _req(detected, f"{BME280}#1", BME280),
    _req(visual, f"{DS18B20}#1", DS18B20),
    _req(visual, f"{PH}#1", PH),
    _req(visual, f"{SOIL}#1", SOIL),
    _req(visual, f"{SOIL}#2", SOIL),
]


SINGLE_METHODS = {
    BME280: (detected, visual, reference),
    BMP280: (detected,),
    DS18B20: (visual, reference),
    PH: (visual, reference),
    EC_BUDGET: (visual,),
    EC_BNC: (visual, reference),
    BH1750: (visual, reference),
    SOIL: (visual, reference),
    FLOAT: (visual, reference),
}
METHOD_NAME = {detected: "auto_detected", visual: "visual_match",
               reference: "exact_reference"}


def _singles():
    """One plan per Standard recipe and per match method the UI can claim."""
    out = {}
    for recipe_id, builders in SINGLE_METHODS.items():
        for builder in builders:
            discovered = (BMP_DISCOVERED if recipe_id == BMP280
                          else BOSCH_DISCOVERED if builder is detected
                          else NOTHING_DISCOVERED)
            out[f"single:{recipe_id}:{METHOD_NAME[builder]}"] = (
                "bp_devkit30", "reported", discovered,
                [_req(builder, f"{recipe_id}#1", recipe_id)])
    return out


def specs():
    """name -> (board, identity source, discovered, requests).

    Representative plans named by UX W09C.10 (BME280, capacitive soil,
    DS18B20 with its pull-up, pH with interface, several compatible
    sensors with shared nets) plus the refusals the reference must show.
    """
    return {
        **_singles(),
        # Two physical copies of one recipe stay two devices.
        "pair_soil_soil": ("bp_devkit30", "reported", NOTHING_DISCOVERED,
                           [_req(visual, f"{SOIL}#1", SOIL),
                            _req(visual, f"{SOIL}#2", SOIL)]),
        "pair_bme280_soil": ("bp_devkit30", "reported", BOSCH_DISCOVERED,
                             [_req(detected, f"{BME280}#1", BME280),
                              _req(visual, f"{SOIL}#1", SOIL)]),
        "pair_bme280_ds18b20": ("bp_devkit30", "reported", BOSCH_DISCOVERED,
                                [_req(detected, f"{BME280}#1", BME280),
                                 _req(visual, f"{DS18B20}#1", DS18B20)]),
        "multi": ("bp_devkit30", "reported", BOSCH_DISCOVERED, MULTI),
        # Intervals are outside the electrical projection: same fingerprint.
        "multi_interval_60": ("bp_devkit30", "reported", BOSCH_DISCOVERED,
                              [{**r, "operational_settings": {"interval_seconds": 60}}
                               if r["instance_key"] == f"{SOIL}#2" else r
                               for r in MULTI]),
        # Refusals.
        "refusal_ph_ec_shared_water": (
            "bp_devkit30", "reported", NOTHING_DISCOVERED,
            [_req(visual, f"{PH}#1", PH), _req(visual, f"{EC_BUDGET}#1", EC_BUDGET)]),
        "refusal_bmp280_not_detected": (
            "bp_devkit30", "reported", NOTHING_DISCOVERED,
            [_req(detected, f"{BMP280}#1", BMP280)]),
        "refusal_unknown_board": ("bp_devkit30", "unknown", NOTHING_DISCOVERED,
                                  [_req(visual, f"{SOIL}#1", SOIL)]),
        "refusal_esp32cam": ("bp_esp32cam", "reported", NOTHING_DISCOVERED,
                             [_req(visual, f"{SOIL}#1", SOIL)]),
    }


def with_board_change(base):
    """Every DevKit-30 plan again on the DevKit-38, its identity confirmed by a
    person: what the hub recomputes at Apply when the board identity changed
    after review, so the reference can show a genuine changed plan (409
    ``wiring_plan_changed``) for any fixture-backed selection."""
    out = dict(base)
    for name, (board, _source, discovered, requests) in base.items():
        if board == "bp_devkit30" and not name.startswith("refusal_"):
            out[f"{name}@bp_devkit38"] = ("bp_devkit38", "manual", discovered, requests)
    return out


def generate():
    out = {}
    for name, (board, source, discovered, requests) in sorted(with_board_change(specs()).items()):
        plan, errors = plan_or_refusal(board, requests, source=source,
                                       discovered=discovered)
        entry = {"board_profile_id": board, "board_identity_source": source,
                 "discovered": discovered, "request": requests}
        if plan is None:
            entry["refusal"] = {"errors": errors}
        else:
            entry["plan"] = {**plan, "plan_fingerprint": plan_fingerprint(plan)}
        out[name] = entry
    return out


def test_the_p3_reference_plans_are_what_the_planner_actually_emits():
    stored = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert stored == generate(), (
        "frontend/reference/first/fixtures/planner-output.json has drifted "
        "from the planner; regenerate it")


def test_the_reference_catalog_is_what_the_hub_serves():
    """Select & Resolve reads these two files; the catalog decides the
    choices, not a frontend map (UX W09C.05)."""
    from nodegarden.recipes.api import list_measurements, list_sensor_recipes

    fixtures = Path(__file__).parents[2] / "frontend/src/api/__fixtures__"
    for name, served in (("sensor-recipes.json", list_sensor_recipes()),
                         ("measurements.json", list_measurements())):
        stored = json.loads((fixtures / name).read_text(encoding="utf-8"))
        assert stored == json.loads(json.dumps(served)), f"{name} drifted"


def test_the_reference_scenarios_mean_what_they_claim():
    plans = generate()
    for name in ("multi", "multi_interval_60", "multi@bp_devkit38"):
        assert "plan" in plans[name], name
    for name in plans:
        if name.startswith(("single:", "pair_")):
            assert "plan" in plans[name], name
        if name.endswith("@bp_devkit38"):
            base = plans[name.split("@")[0]]["plan"]["plan_fingerprint"]
            assert plans[name]["plan"]["plan_fingerprint"] != base, name
    for name in plans:
        if name.startswith("refusal_"):
            assert "refusal" in plans[name], name
    multi = plans["multi"]["plan"]
    assert multi["plan_fingerprint"] == plans["multi_interval_60"]["plan"]["plan_fingerprint"]
    # One BME280 is one physical device with three outputs.
    air = [d for d in multi["devices"] if d["recipe_id"] == BME280]
    assert len(air) == 1 and len(air[0]["provides"]) == 3
    # Two soil probes stay two devices.
    assert len([d for d in multi["devices"] if d["recipe_id"] == SOIL]) == 2
    ds = plans[f"single:{DS18B20}:visual_match"]["plan"]["devices"][0]
    assert ds["external_parts"], "DS18B20 needs its pull-up"
    # Positive BMP280 evidence plans; without it the planner refuses.
    assert "plan" in plans[f"single:{BMP280}:auto_detected"]


if __name__ == "__main__":
    if sys.argv[1:] != ["--write"]:
        sys.exit("usage: test_alpha_p3_reference_plans.py --write")
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(generate(), indent=2, sort_keys=True) + "\n",
                       encoding="utf-8")
    print(f"wrote {FIXTURE}")

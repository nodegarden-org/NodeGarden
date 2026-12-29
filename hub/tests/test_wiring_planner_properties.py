"""Properties that must hold for EVERY plan the Standard planner produces.

The acceptance tests in ``test_wiring_planner.py`` pin exact answers for cases
chosen by hand. This module asserts the invariants those answers are instances
of, over a deterministically generated corpus wide enough to reach combinations
nobody would think to write down.

Generation is deterministic and replayable. Every case carries a stable
``case_id`` built from its own content, so a failure names the exact request
that produced it and re-running reproduces it — there is no seed to lose and no
run that cannot be repeated.

The strongest property here is the first one: a successful plan, projected into
a node config and handed to the REAL config validator, must produce zero
errors. A planner that can emit a config the apply path rejects is a planner
that fails after the user has already wired the hardware up.
"""

from nodegarden.boards import model as board_model
from nodegarden.boards.catalog import BOARD_PROFILES, as_map
from nodegarden.onboarding.config_validator import validate as validate_config
from nodegarden.recipes import model as recipe_model
from nodegarden.recipes.catalog import recipe_by_id
from nodegarden.wiring import errors as err
from nodegarden.wiring.model import (
    TARGET_KINDS,
    electrical_projection,
    plan_fingerprint,
    serialize_canonical,
    validate_plan,
)

from wiring_stress_support import (
    STANDARD_BOARDS,
    plan_or_refusal,
    planned_corpus,
)

# Planned once for the whole module; every invariant below reads the same
# plans rather than recomputing ten thousand of them per property.
CORPUS = planned_corpus()
PLANNED = [entry for entry in CORPUS if entry[4] is not None]
REFUSED = [entry for entry in CORPUS if entry[4] is None]

BOARDS = {board["board_profile_id"]: board for board in BOARD_PROFILES}


def _pin_map(board_id, kwargs):
    return board_model.project_pin_map(
        as_map(BOARDS[board_id]["pins"]), kwargs.get("runtime_facts") or {})


# ═══════════════════════════════════════════════════════════════
# 0. The corpus itself
# ═══════════════════════════════════════════════════════════════


def test_the_corpus_is_large_enough_to_be_worth_calling_a_corpus():
    """The stress target: broad combination coverage across every Standard
    board, not a magic number."""
    assert len(CORPUS) >= 10000
    assert set(STANDARD_BOARDS) <= {entry[1] for entry in CORPUS}
    assert len(PLANNED) > 5000, "too few successful plans to prove much"
    assert len(REFUSED) > 500, "too few refusals to prove much"


def test_every_generated_case_has_a_unique_stable_id():
    """A failure has to name a request someone can re-run."""
    ids = [entry[0] for entry in CORPUS]
    assert len(ids) == len(set(ids))


# ═══════════════════════════════════════════════════════════════
# 1. A successful plan is never an invalid config
# ═══════════════════════════════════════════════════════════════


def test_every_successful_plan_survives_the_real_config_validator():
    """The strongest property in the suite.

    The planner runs this check on itself; running it again from the outside is
    the point. If the two ever disagree, the plan the user reviewed is not the
    config the node would accept — and they find out after wiring it up.
    """
    for case_id, board_id, _requests, kwargs, plan, _errors in PLANNED:
        board = BOARDS[board_id]
        facts = kwargs.get("runtime_facts") or {}
        problems = validate_config(
            {
                "power_policy": kwargs.get("power_policy", "wired"),
                "devices": plan["config_devices"],
                "intervals": plan["config_intervals"],
            },
            has_camera=bool(board["has_camera"]),
            psram_size=1 if facts.get("has_psram") else 0,
            pin_map=_pin_map(board_id, kwargs),
            runtime_facts=facts,
        )
        owned = [problem for problem in problems
                 if problem["field"].startswith(("devices", "intervals"))]
        assert owned == [], f"{case_id}: {owned}"


def test_every_successful_plan_passes_its_own_structural_validation():
    for case_id, board_id, _requests, kwargs, plan, _errors in PLANNED:
        assert validate_plan(plan, _pin_map(board_id, kwargs)) == [], case_id


# ═══════════════════════════════════════════════════════════════
# 2. Every terminal resolved, exactly once, to an allowed kind
# ═══════════════════════════════════════════════════════════════


def test_every_recipe_terminal_resolves_to_exactly_one_allowed_target():
    """No terminal silently omitted, none invented, none resolved twice."""
    for case_id, _board_id, _requests, _kwargs, plan, _errors in PLANNED:
        for device in plan["devices"]:
            recipe = recipe_by_id(device["recipe_id"])
            expected = [terminal["label"] for terminal in recipe["terminals"]]
            resolved = [entry["terminal"]
                        for entry in device["resolved_terminals"]]
            assert resolved == expected, (
                f"{case_id}: {device['device_id']} terminals drifted from its "
                f"recipe")
            for entry in device["resolved_terminals"]:
                assert entry["target"]["kind"] in TARGET_KINDS, case_id
                if entry["required"]:
                    assert entry["target"]["kind"] != "not_connected", (
                        f"{case_id}: required terminal left unconnected")


# ═══════════════════════════════════════════════════════════════
# 3. No forbidden GPIO, ever — checked independently of the planner
# ═══════════════════════════════════════════════════════════════


def test_no_emitted_gpio_is_absent_from_the_board_or_restricted():
    """Re-derived from BoardProfile truth, not from preferred_resources.

    ``preferred_resources`` is a preference list, and trusting it as the
    existence test is exactly the bug that put a probe on a FireBeetle pin the
    header does not bring out.
    """
    for case_id, board_id, _requests, kwargs, plan, _errors in PLANNED:
        pin_map = as_map(BOARDS[board_id]["pins"])
        facts = kwargs.get("runtime_facts") or {}

        for device in plan["devices"]:
            recipe = recipe_by_id(device["recipe_id"])
            wanted = {q["kind"]: q for q in recipe["resource_requirements"]}
            for entry in device["resolved_terminals"]:
                target = entry["target"]
                if target["kind"] != "gpio":
                    continue
                gpio = target["gpio"]
                pin = pin_map.get(str(gpio))
                assert pin is not None, (
                    f"{case_id}: GPIO{gpio} is not on {board_id}")
                assert board_model.is_standard_available(pin, facts), (
                    f"{case_id}: GPIO{gpio} carries an active restriction")
                assert pin["label"] == target["board_label"], case_id

                role = target["role"]
                assert role in wanted, (
                    f"{case_id}: {device['device_id']} got a {role} pin its "
                    f"recipe never asked for")
                if role == recipe_model.ADC_INPUT:
                    assert pin["analog_in"] and pin["adc"] == "adc1", (
                        f"{case_id}: GPIO{gpio} is not an ADC1 input")
                if role == recipe_model.ONEWIRE_BUS:
                    assert pin["digital_in"] and pin["digital_out"], case_id
                if role == recipe_model.DIGITAL_INPUT:
                    assert pin["digital_in"], case_id
                    if wanted[role]["params"].get("requires_internal_pull_up"):
                        assert pin["internal_pull"], (
                            f"{case_id}: GPIO{gpio} has no internal pull-up")


def test_no_exclusive_gpio_is_ever_handed_to_two_devices():
    for case_id, _board_id, _requests, _kwargs, plan, _errors in PLANNED:
        owners: dict[int, str] = {}
        bus_gpios = {line["gpio"] for bus in plan["shared_buses"]
                     for line in bus["lines"].values()}
        for device in plan["devices"]:
            for entry in device["resolved_terminals"]:
                target = entry["target"]
                if target["kind"] != "gpio":
                    continue
                gpio = target["gpio"]
                assert gpio not in owners, (
                    f"{case_id}: GPIO{gpio} allocated to {owners.get(gpio)} "
                    f"and {device['device_id']}")
                assert gpio not in bus_gpios, (
                    f"{case_id}: GPIO{gpio} is both a bus line and exclusive")
                owners[gpio] = device["device_id"]


# ═══════════════════════════════════════════════════════════════
# 4. Determinism
# ═══════════════════════════════════════════════════════════════


def test_replanning_every_generated_case_is_byte_identical():
    """The no-op guarantee, over the whole corpus."""
    for case_id, board_id, requests, kwargs, plan, errors in CORPUS:
        again, again_errors = plan_or_refusal(board_id, requests, **kwargs)
        if plan is None:
            assert again is None, case_id
            assert again_errors == errors, case_id
        else:
            assert serialize_canonical(again) == serialize_canonical(plan), (
                case_id)


def test_request_order_never_changes_the_plan():
    """``instance_key`` is the canonical order; array order is not meaning.

    Two users who ticked the same boxes in a different sequence must not be
    told to wire their identical hardware differently.
    """
    for case_id, board_id, requests, kwargs, plan, errors in CORPUS:
        flipped, flipped_errors = plan_or_refusal(
            board_id, list(reversed(requests)), **kwargs)
        if plan is None:
            assert flipped is None, case_id
            assert flipped_errors == errors, f"{case_id}: refusals reordered"
        else:
            assert serialize_canonical(flipped) == serialize_canonical(plan), (
                case_id)


# ═══════════════════════════════════════════════════════════════
# 5. Refusals are honest
# ═══════════════════════════════════════════════════════════════


def test_no_refusal_ever_carries_a_partial_plan():
    """Either a complete plan or a structured refusal. Never "here is what I
    managed to fit"."""
    for case_id, _board_id, _requests, _kwargs, plan, errors in CORPUS:
        assert (plan is None) != (errors is None), case_id
        for entry in errors or ():
            assert entry["code"] in err.PLANNER_ERROR_CODES, case_id
            assert isinstance(entry["message"], str) and entry["message"]
            assert isinstance(entry["context"], dict)


def test_resource_exhaustion_counts_are_truthful():
    """``requested`` and ``available`` reach the user's screen verbatim.

    An exhaustion reporting room for six when six were asked for tells someone
    their request should have worked, and leaves them nothing to change.
    """
    seen = 0
    for case_id, _board_id, _requests, _kwargs, _plan, errors in REFUSED:
        for entry in errors:
            if entry["code"] != err.RESOURCE_EXHAUSTED:
                continue
            seen += 1
            context = entry["context"]
            assert context["requested"] > context["available"], (
                f"{case_id}: exhaustion claims room for "
                f"{context['available']} of {context['requested']} requested")
            if "candidate_gpios" in context:
                assert len(context["candidate_gpios"]) == context["available"]
                assert len(context["requesting"]) <= context["requested"]
    assert seen > 100


def test_every_device_named_in_an_exhaustion_was_actually_requested():
    for case_id, _board_id, requests, _kwargs, _plan, errors in REFUSED:
        keys = {entry["instance_key"] for entry in requests}
        for entry in errors:
            for instance_key in entry["context"].get("requesting", ()):
                assert instance_key in keys, case_id


# ═══════════════════════════════════════════════════════════════
# 6. Shared topology
# ═══════════════════════════════════════════════════════════════


def test_shared_nets_state_their_fanout_and_branching_honestly():
    for case_id, board_id, _requests, _kwargs, plan, _errors in PLANNED:
        for net in plan["shared_nets"]:
            rail = next(entry for entry in BOARDS[board_id]["power_rails"]
                        if entry["rail"] == net["board_rail"])
            assert net["board_pin_count"] == rail["pin_count"], case_id
            assert net["fanout"] == len(net["members"]), case_id
            assert net["distribution_required"] == (
                net["fanout"] > net["board_pin_count"]), case_id


def test_every_i2c_device_lands_on_the_one_shared_bus():
    """One bus per board. Not one per device, and never a second pair."""
    for case_id, board_id, _requests, _kwargs, plan, _errors in PLANNED:
        board = BOARDS[board_id]
        assert len(plan["shared_buses"]) <= 1, case_id
        i2c_devices = [device for device in plan["devices"]
                       if device["interface"] == "i2c"]
        if not i2c_devices:
            assert plan["shared_buses"] == [], case_id
            continue

        bus = plan["shared_buses"][0]
        assert bus["lines"]["sda"]["gpio"] == board["i2c_sda_pin"], case_id
        assert bus["lines"]["scl"]["gpio"] == board["i2c_scl_pin"], case_id
        assert {member["device_id"] for member in bus["members"]} == {
            device["device_id"] for device in i2c_devices}, case_id

        addresses = [member["standard_address"] for member in bus["members"]]
        assert len(addresses) == len(set(addresses)), (
            f"{case_id}: two modules answering at one address were planned")

        for device in i2c_devices:
            lines = {entry["target"].get("line")
                     for entry in device["resolved_terminals"]
                     if entry["target"]["kind"] == "shared_bus_line"}
            assert lines == {"sda", "scl"}, case_id


# ═══════════════════════════════════════════════════════════════
# 7. External parts belong to their own instance
# ═══════════════════════════════════════════════════════════════


def test_every_external_part_is_placed_against_its_own_device():
    """Four DS18B20 probes need four pull-up resistors, each across its own
    probe's data line. One resistor drawn for all four would read as the
    multidrop bus this Alpha deliberately does not do."""
    for case_id, _board_id, _requests, _kwargs, plan, _errors in PLANNED:
        for device in plan["devices"]:
            recipe = recipe_by_id(device["recipe_id"])
            assert [part["part_id"] for part in device["external_parts"]] == [
                part["part_id"] for part in recipe["external_parts"]], case_id
            for part in device["external_parts"]:
                for endpoint in part["endpoints"]:
                    if endpoint["kind"] != "sensor_terminal":
                        continue
                    assert endpoint["device_id"] == device["device_id"], (
                        f"{case_id}: {part['part_id']} is anchored to "
                        f"{endpoint['device_id']}, not {device['device_id']}")
                    assert endpoint["instance_key"] == device["instance_key"]


def test_no_instance_is_merged_lost_or_invented():
    for case_id, _board_id, requests, _kwargs, plan, _errors in PLANNED:
        keys = [device["instance_key"] for device in plan["devices"]]
        ids = [device["device_id"] for device in plan["devices"]]
        assert len(keys) == len(set(keys)) == len(ids) == len(set(ids)), case_id
        assert set(keys) == {entry["instance_key"] for entry in requests}, (
            f"{case_id}: planned instances differ from requested ones")


# ═══════════════════════════════════════════════════════════════
# 8. Fingerprint
# ═══════════════════════════════════════════════════════════════


def test_no_two_distinct_electrical_projections_share_a_fingerprint():
    """Not a cryptographic claim. A collision would let the apply guard accept
    a plan the user never saw."""
    seen: dict[str, str] = {}
    for case_id, _board_id, _requests, _kwargs, plan, _errors in PLANNED:
        projection = serialize_canonical(electrical_projection(plan))
        fingerprint = plan_fingerprint(plan)
        if fingerprint in seen:
            assert seen[fingerprint] == projection, (
                f"{case_id}: fingerprint collision on different wiring")
        seen[fingerprint] = projection
    assert len(seen) > 500

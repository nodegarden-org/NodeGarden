"""The Standard WiringPlanner.

    trusted BoardProfile
  + physical SensorRecipe instances
  + hardware match provenance
  + allowed operational settings
  ------------------------------------
  = one deterministic, complete WiringPlan

Standard Mode only. Pro/custom planning is a different authority with
different rules and is not implemented here; the refusals this planner returns
are the seam it will hang off.


What "deterministic" means and why it is not negotiable
-------------------------------------------------------
The same canonical request must always produce the same allocation, because a
plan is a physical instruction that a person acts on with a screwdriver. A
planner that answered "GPIO34" on Monday and "GPIO35" on Tuesday for the same
node would be telling someone their existing wiring is wrong.

So: no solver, no search heuristics that depend on dict ordering, no
environment. Requests are canonicalised by ``instance_key`` before anything
reads them, candidates come out of BoardProfile in a stated order, and the
only search is a bounded depth-first walk over an already-ordered candidate
list. The first feasible assignment in that order IS the answer.

``instance_key`` is therefore load-bearing in one more way than it looks: when
two devices want the same class of resource, it is the tie-break, and a client
that wants a particular probe on the board's preferred pin controls that by
naming the instance. It is not an arbitrary handle.


What the planner refuses to guess
---------------------------------
Every one of these was a real way to produce a plausible, wrong plan:

  - a board whose identity was never established (a legacy row still carries
    the id the old guessing path wrote)
  - hardware the user declared themselves, planned as if it were the
    qualified recipe
  - an auto-detection the client asserted and the hub cannot corroborate
  - a second I2C address, "solved" by assuming the user's strap is different
  - a pin the board does not physically bring out
"""

from __future__ import annotations

from collections import Counter

from ..boards import model as board_model
from ..boards.catalog import as_map, profile as board_profile
from ..onboarding.config_validator import (
    derive_measurement_ids,
    validate as validate_config,
)
from ..recipes import model as recipe_model
from ..recipes.catalog import recipe_by_id
from ..recipes.provenance import (
    match_provenance,
    validate_provenance,
    is_standard_eligible_method,
)
from . import errors as err
from .device_ids import allocate_device_ids
from .model import (
    ADDRESS_RUNTIME_PROBED,
    BUS_I2C,
    FACT_DEVICE_ID_PRESERVED,
    FACT_I2C_BUS_SHARED,
    FACT_MULTI_OUTPUT_DEVICE,
    FACT_POWER_DISTRIBUTION_REQUIRED,
    NET_GROUND,
    NET_POWER,
    PLAN_SCHEMA_VERSION,
    PLANNER_VERSION,
    STANDARD_MODE,
    bus_line,
    bus_member,
    gpio_target,
    module_local_target,
    net_member,
    not_connected_target,
    part_endpoint_net,
    part_endpoint_terminal,
    planner_fact,
    resolved_external_part,
    serialize_canonical,
    shared_bus,
    shared_bus_line_target,
    shared_net,
    shared_net_target,
    validate_plan,
)

# The interval onboarding has always defaulted to. The planner does not own
# sampling cadence — it owns hardware — so it takes the established default
# rather than inventing a policy, and refuses rather than inventing a
# battery-safe number when that default is not legal for the node.
DEFAULT_INTERVAL_SECONDS = 30

# Operational settings the planner will carry into the config. Closed, and
# checked against PLANNER_OWNED_CONFIG_KEYS below: an operational setting must
# never be able to reach a pin, a bus or a device type.
OPERATIONAL_SETTING_KEYS = ("interval_seconds",)

GROUND_NET_ID = "gnd"
I2C_BUS_ID = "i2c_0"

# Exclusive resource kinds, and the BoardProfile preference pool each draws
# from. The pools are the board's own ordering — "which pin to spend first" is
# a board opinion, not a planner one.
EXCLUSIVE_POOLS = {
    recipe_model.ADC_INPUT: "analog",
    recipe_model.ONEWIRE_BUS: "onewire",
    recipe_model.DIGITAL_INPUT: "digital",
}

# Allocation order tie-break after candidate count. Scarcer classes first so a
# plentiful digital input never eats the last ADC1 pin.
_KIND_RANK = {
    recipe_model.ADC_INPUT: 0,
    recipe_model.ONEWIRE_BUS: 1,
    recipe_model.DIGITAL_INPUT: 2,
}

# No board NodeGarden plans exposes forty usable pins, so a request an order of
# magnitude past that is a payload rather than a node someone is building. It
# is refused by counting, before the pairwise compatibility check — which is
# quadratic in devices, as comparing every pair has to be — gets to run.
#
# This is NOT an allocation limit. Allocation itself is exact and polynomial;
# the cap exists so that one oversized request cannot buy a lot of CPU with a
# very small amount of JSON.
_MAX_PLAN_DEVICES = 256


# ── Candidate enumeration ──────────────────────────────────────


def _satisfies(kind, pin, requirement):
    """Can this physical pin serve this resource requirement?"""
    if kind == recipe_model.ADC_INPUT:
        # ADC2 shares its hardware with the Wi-Fi radio and cannot be read
        # while the radio is up, which on a NodeGarden node is always.
        return bool(pin["analog_in"]) and pin["adc"] == "adc1"
    if kind == recipe_model.ONEWIRE_BUS:
        # OneWire is bidirectional open-drain: the pin has to drive as well as
        # read, which rules out the input-only pads.
        return bool(pin["digital_in"]) and bool(pin["digital_out"])
    if kind == recipe_model.DIGITAL_INPUT:
        if not pin["digital_in"]:
            return False
        if requirement["params"].get("requires_internal_pull_up"):
            return bool(pin["internal_pull"])
        return True
    return False


def _candidates(board, pin_map, runtime_facts, kind, requirement):
    """Every pin that could serve this requirement, in board preference order.

    Preference is a preference, not a second existence test. A pin absent from
    ``preferred_resources`` is still physically there and still offerable; it
    simply ranks after the ones the board would rather spend. Physical
    existence comes from pin_map and nowhere else.
    """
    eligible = [
        pin["gpio"]
        for pin in pin_map.values()
        # Standard Mode offers a pin only with no active restriction at all.
        # An unresolved conditional counts as active — "we could not tell
        # whether the SD card owns this pin" must not read as "it is free".
        if board_model.is_standard_available(pin, runtime_facts)
        and _satisfies(kind, pin, requirement)
    ]
    eligible_set = set(eligible)
    preferred = board["preferred_resources"].get(EXCLUSIVE_POOLS[kind]) or []

    ordered = [gpio for gpio in preferred if gpio in eligible_set]
    ordered += sorted(gpio for gpio in eligible_set if gpio not in set(preferred))
    return ordered


def _adjacency(requirements, reserved):
    """Each requirement's candidate pins, in board preference order.

    ``reserved`` holds pins already committed to devices that are physically
    installed. They are dropped outright rather than merely deprioritised: a
    wire that exists is a fixed point, and a new sensor allocates around it.
    """
    blocked = set(reserved)
    return [
        [gpio for gpio in requirement["candidates"] if gpio not in blocked]
        for requirement in requirements
    ]


def _augment(index, adjacency, holder_of, visited, frozen):
    """One augmenting-path search (Kuhn's). Mutates ``holder_of`` on success.

    Returns False without having changed anything, so a failed attempt costs
    nothing to undo. ``frozen`` pins are already committed to an earlier
    requirement and are invisible to the search — which is also what keeps the
    requirements holding them from being displaced, since a pin is the only way
    to reach its owner.
    """
    for gpio in adjacency[index]:
        if gpio in frozen or gpio in visited:
            continue
        visited.add(gpio)
        holder = holder_of.get(gpio)
        if holder is None or _augment(holder, adjacency, holder_of, visited,
                                      frozen):
            holder_of[gpio] = index
            return True
    return False


def _maximum_matching(adjacency):
    """{gpio: requirement index} of maximum size. Exact, and polynomial.

    Assigning one pin per requirement with no pin used twice IS bipartite
    matching, so it is solved as one rather than searched. The previous bounded
    depth-first walk could spend its whole budget proving one deep subtree
    infeasible and return "exhausted" for a request that had a valid plan a
    single backtrack away — a refusal the user could do nothing about, for
    wiring that would have worked.
    """
    holder_of: dict[int, int] = {}
    for index in range(len(adjacency)):
        _augment(index, adjacency, holder_of, set(), frozenset())
    return holder_of


def _canonical_assignment(adjacency, holder_of):
    """Exact, deterministic allocation. Returns {index: gpio}.

    The answer is unchanged from the depth-first walk this replaces: the
    FIRST feasible assignment in (requirement order, board preference order).
    Requirements arrive already ordered most-constrained-first and each carries
    its candidates in board preference order, so that assignment is the
    canonical one, and it is what a person's existing wiring was planned
    against.

    It is reached differently. Each requirement takes its most-preferred pin
    that still leaves every remaining requirement placeable, tested by trying
    to repair the given perfect matching around that choice. Committing only to
    choices that keep the whole set satisfiable is what makes the walk
    backtrack-free, and the result identical to an unbounded search rather than
    merely close to it.
    """
    holder_of = dict(holder_of)
    pin_of = {index: gpio for gpio, index in holder_of.items()}
    frozen: set[int] = set()
    chosen: dict[int, int] = {}

    for index in range(len(adjacency)):
        for gpio in adjacency[index]:
            if gpio in frozen:
                continue
            if pin_of[index] != gpio:
                displaced = holder_of.get(gpio)
                del holder_of[pin_of[index]]
                holder_of[gpio] = index
                if displaced is not None and not _augment(
                    displaced, adjacency, holder_of, set(), frozen | {gpio},
                ):
                    holder_of[gpio] = displaced
                    holder_of[pin_of[index]] = index
                    continue
                pin_of = {i: g for g, i in holder_of.items()}
            chosen[index] = gpio
            frozen.add(gpio)
            break

    return chosen


# ── Request validation ─────────────────────────────────────────


def _validate_operational_settings(instance_key, settings):
    problems = []
    for key, value in sorted(settings.items()):
        if key not in OPERATIONAL_SETTING_KEYS:
            problems.append(err.planner_error(
                err.INVALID_OPERATIONAL_SETTING,
                f"{key!r} is not an operational setting the planner accepts",
                instance_key=instance_key, setting=key,
                accepted=list(OPERATIONAL_SETTING_KEYS),
            ))
            continue
        if key == "interval_seconds":
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                problems.append(err.planner_error(
                    err.INVALID_OPERATIONAL_SETTING,
                    "interval_seconds must be a positive integer",
                    instance_key=instance_key, setting=key, value=value,
                ))
    return problems


def _detected_device_types(discovered):
    """Device types the HUB has discovery evidence for on this node.

    Discovery reports a chip-ID-verified type name for the Bosch parts and
    nothing else: the BH1750 ACKs on the scan and is dropped, and the OneWire
    array is always empty. Modelling that honestly is what keeps
    ``auto_detected`` from becoming a field a client can simply assert.
    """
    if not isinstance(discovered, dict):
        return set()
    found = set()
    i2c = discovered.get("i2c")
    if isinstance(i2c, list):
        found.update(entry for entry in i2c if isinstance(entry, str))
    onewire = discovered.get("onewire")
    if isinstance(onewire, dict):
        for device_type, roms in onewire.items():
            if isinstance(roms, list) and roms:
                found.add(device_type)
    return found


def _resolve_provenance(instance_key, recipe, claimed, detected_types):
    """Establish why we believe this device is this recipe, or refuse.

    Returns ``(record, errors)``. The record is built HERE, from the hub's own
    facts, rather than being accepted from the caller — for auto-detection it
    has to be, and for the rest it keeps one writer for a document that is
    about to be persisted as provenance.
    """
    method = claimed.get("match_method")
    if method not in recipe_model.MATCH_METHODS:
        return None, [err.planner_error(
            err.INVALID_MATCH_PROVENANCE,
            f"unknown match method {method!r}",
            instance_key=instance_key, recipe_id=recipe["recipe_id"],
            match_method=method,
            accepted=list(recipe["match_methods"]),
        )]

    if method == recipe_model.CUSTOM:
        return None, [err.planner_error(
            err.CUSTOM_HARDWARE_REQUIRES_PRO,
            "Custom hardware has not been matched to this recipe, so Standard "
            "Mode cannot apply the recipe's wiring to it",
            instance_key=instance_key, recipe_id=recipe["recipe_id"],
            match_method=method,
            standard_methods=list(recipe_model.MATCH_METHODS[:3]),
        )]

    if not is_standard_eligible_method(method):
        return None, [err.planner_error(
            err.INVALID_MATCH_PROVENANCE,
            f"{method!r} is not evidence a Standard plan can be built on",
            instance_key=instance_key, recipe_id=recipe["recipe_id"],
            match_method=method,
        )]

    if method not in recipe["match_methods"]:
        return None, [err.planner_error(
            err.INVALID_MATCH_PROVENANCE,
            f"this recipe does not offer {method!r}",
            instance_key=instance_key, recipe_id=recipe["recipe_id"],
            match_method=method, offered=list(recipe["match_methods"]),
        )]

    if method == recipe_model.AUTO_DETECTED:
        # Client-provided auto-detection is not authority. Either the hub's
        # own discovery evidence names this device type on this node, or the
        # claim does not stand — regardless of how convincing the chip id the
        # client attached looks.
        if recipe["device_type"] not in detected_types:
            return None, [err.planner_error(
                err.INVALID_MATCH_PROVENANCE,
                "the hub has no discovery evidence for this device on this "
                "node, so it cannot record an auto-detected match",
                instance_key=instance_key, recipe_id=recipe["recipe_id"],
                match_method=method, device_type=recipe["device_type"],
                detected=sorted(detected_types),
                reason="auto_detection_not_evidenced",
            )]
        evidence = {
            "kind": "i2c_chip_id",
            "source": "node_discovery",
            "detected_device_type": recipe["device_type"],
        }

    elif method == recipe_model.EXACT_REFERENCE:
        claim = claimed.get("reference") or {}
        matched = [
            entry for entry in recipe["reference_hardware"]
            if entry["manufacturer"] == claim.get("manufacturer")
            and entry["model"] == claim.get("model")
        ]
        if not matched:
            return None, [err.planner_error(
                err.INVALID_MATCH_PROVENANCE,
                "the named product is not reference hardware for this recipe",
                instance_key=instance_key, recipe_id=recipe["recipe_id"],
                match_method=method, claimed=claim,
                reference_hardware=[
                    {"manufacturer": e["manufacturer"], "model": e["model"]}
                    for e in recipe["reference_hardware"]
                ],
                reason="reference_not_in_recipe",
            )]
        evidence = {
            "kind": "reference",
            "manufacturer": matched[0]["manufacturer"],
            "model": matched[0]["model"],
            "role": matched[0]["role"],
        }

    else:  # VISUAL_MATCH
        hints = recipe["identification"]
        claimed_profile = claimed.get("visual_profile")
        if hints is None or claimed_profile != hints["visual_profile"]:
            return None, [err.planner_error(
                err.INVALID_MATCH_PROVENANCE,
                "the visual profile does not belong to this recipe",
                instance_key=instance_key, recipe_id=recipe["recipe_id"],
                match_method=method, claimed=claimed_profile,
                expected=hints["visual_profile"] if hints else None,
                reason="visual_profile_mismatch",
            )]
        evidence = {"kind": "visual", "visual_profile": hints["visual_profile"]}

    record = match_provenance(
        recipe["recipe_id"], recipe["recipe_version"], method, evidence,
    )
    problems = validate_provenance(record)
    if problems:
        return None, [err.planner_error(
            err.INVALID_MATCH_PROVENANCE, "; ".join(problems),
            instance_key=instance_key, recipe_id=recipe["recipe_id"],
        )]
    return record, []


def _validate_request(request, detected_types):
    """One physical device request -> (recipe, provenance) or refusals."""
    instance_key = request["instance_key"]
    recipe_id = request.get("recipe_id")
    try:
        recipe = recipe_by_id(recipe_id)
    except KeyError:
        return None, None, [err.planner_error(
            err.UNKNOWN_RECIPE, f"no such recipe: {recipe_id!r}",
            instance_key=instance_key, recipe_id=recipe_id,
        )]

    problems = []
    requested_version = request.get("recipe_version")
    if requested_version != recipe["recipe_version"]:
        # Deliberately not an upgrade. A version bump is a claim that a stored
        # match may no longer describe what is installed, so silently planning
        # the new one against an old selection would spend that signal.
        problems.append(err.planner_error(
            err.RECIPE_VERSION_MISMATCH,
            "the catalog no longer carries the requested recipe version",
            instance_key=instance_key, recipe_id=recipe_id,
            requested_version=requested_version,
            catalog_version=recipe["recipe_version"],
        ))

    support = recipe["support_level"]
    if support == recipe_model.DETECTED_ONLY:
        # Honoured when the node actually found it; never proposed. Selecting
        # one by hand would be recommending the sensor that does less.
        if recipe["device_type"] not in detected_types:
            problems.append(err.planner_error(
                err.DETECTED_ONLY_NOT_DETECTED,
                "this hardware is only planned when the node reports finding "
                "it, and this node did not",
                instance_key=instance_key, recipe_id=recipe_id,
                device_type=recipe["device_type"],
                support_level=support, detected=sorted(detected_types),
            ))
    elif support != recipe_model.STANDARD:
        problems.append(err.planner_error(
            err.RECIPE_NOT_STANDARD_SUPPORTED,
            f"support level {support!r} is not plannable in Standard Mode",
            instance_key=instance_key, recipe_id=recipe_id,
            support_level=support,
        ))

    contract = recipe_model.validate(recipe)
    if contract or not recipe_model.physical_contract_complete(recipe):
        problems.append(err.planner_error(
            err.INVALID_RECIPE_CONTRACT,
            "this recipe does not say enough for a plan to be built from it",
            instance_key=instance_key, recipe_id=recipe_id,
            problems=contract,
        ))

    provenance, provenance_problems = _resolve_provenance(
        instance_key, recipe, request.get("match_provenance") or {},
        detected_types,
    )
    problems += provenance_problems
    problems += _validate_operational_settings(
        instance_key, request.get("operational_settings") or {},
    )

    if problems:
        return None, None, problems
    return recipe, provenance, []


# ── Conflict detection ─────────────────────────────────────────


def _compatibility_conflicts(accepted):
    """Every blocked pairing, found symmetrically and reported in one order.

    Only the pH recipe declares the conductivity conflict. Asking the EC
    recipe has to find it too, or the answer would depend on which device the
    planner happened to iterate first — which is exactly the kind of
    order-dependent refusal a user cannot reproduce or reason about.
    """
    problems = []
    for i, left in enumerate(accepted):
        for right in accepted[i + 1:]:
            conflict = recipe_model.standard_conflict(
                left["recipe"], right["recipe"],
            )
            if conflict is None:
                continue
            problems.append(err.planner_error(
                err.RECIPE_COMPATIBILITY_CONFLICT,
                conflict["note"] or "these two cannot be planned together",
                instances=[left["instance_key"], right["instance_key"]],
                recipes=[left["recipe"]["recipe_id"],
                         right["recipe"]["recipe_id"]],
                reason_code=conflict["reason_code"],
                declared_by=conflict["declared_by"],
                applies_to=conflict["applies_to"],
                category=conflict["with_category"],
                standard_policy=conflict["standard_policy"],
            ))
    return problems


def _i2c_conflicts(i2c_devices):
    """Two modules answering at the same address on one bus.

    Not solved by assuming the user's ADDR/SDO strap is different. Standard
    Mode leaves those terminals unconnected — that is what the recipe says and
    what the guide will tell the user — so both modules really do answer at
    their default, and the honest answer is that this pair does not work on
    one node.
    """
    problems = []
    by_address: dict[str, list] = {}
    for entry in i2c_devices:
        by_address.setdefault(entry["standard_address"], []).append(entry)

    for address, members in sorted(by_address.items()):
        if len(members) < 2:
            continue
        problems.append(err.planner_error(
            err.I2C_ADDRESS_CONFLICT,
            "both modules answer at this address with their address-select "
            "terminal left unconnected, and Standard Mode does not strap one "
            "of them to its alternate",
            address=address,
            instances=[m["instance_key"] for m in members],
            devices=[m["device_id"] for m in members],
            recipes=[m["recipe"]["recipe_id"] for m in members],
            bus_id=I2C_BUS_ID,
        ))
    return problems


# ── Board resolution ───────────────────────────────────────────


def _resolve_board(node_id, board_profile_id, board_identity_source):
    problems = []
    if not board_model.is_trusted_identity(board_identity_source):
        # A legacy row may still carry bp_devkit30 from the days when discovery
        # guessed it. Showing that is fine; wiring a probe because of it is not.
        problems.append(err.planner_error(
            err.BOARD_IDENTITY_REQUIRED,
            "this node's board has not been established, and Standard planning "
            "will not guess one",
            node_id=node_id, board_profile_id=board_profile_id,
            board_identity_source=board_identity_source,
            trusted_sources=list(board_model.TRUSTED_IDENTITY_SOURCES),
        ))
        return None, problems

    try:
        board = board_profile(board_profile_id)
    except KeyError:
        problems.append(err.planner_error(
            err.BOARD_IDENTITY_REQUIRED,
            f"no board profile named {board_profile_id!r}",
            node_id=node_id, board_profile_id=board_profile_id,
        ))
        return None, problems

    eligibility = board["standard_planning"]
    if not eligibility["enabled"]:
        problems.append(err.planner_error(
            err.BOARD_NOT_STANDARD_PLANNABLE,
            eligibility["note"] or "this board is not planned in Standard Mode",
            node_id=node_id, board_profile_id=board_profile_id,
            reason=eligibility["reason"],
        ))
        return None, problems

    return board, problems


def _rail(board, rail_id):
    for entry in board["power_rails"]:
        if entry["rail"] == rail_id:
            return entry
    return None


# ── Planning ───────────────────────────────────────────────────


def plan_standard(*, node_id, board_profile_id, board_identity_source,
                  requests, runtime_facts=None, discovered=None,
                  power_policy="wired", previous_plan=None):
    """Build one WiringPlan, or raise PlannerRefusal with every reason.

    The caller supplies node truth (which board, how the identity was
    established, what the node discovered); board truth comes from the
    BoardProfile catalog and sensor truth from the SensorRecipe catalog. The
    planner reads no other hardware source, and writes nothing.
    """
    runtime_facts = runtime_facts or {}
    detected_types = _detected_device_types(discovered)

    board, problems = _resolve_board(
        node_id, board_profile_id, board_identity_source,
    )
    if problems:
        raise err.PlannerRefusal(problems)

    # Canonical order, before anything reads the list. Everything downstream
    # is order-independent because of this one line.
    ordered = sorted(requests, key=lambda r: r["instance_key"])
    seen = Counter(entry["instance_key"] for entry in ordered)
    for key in sorted(k for k, count in seen.items() if count > 1):
        problems.append(err.planner_error(
            err.DUPLICATE_INSTANCE_KEY,
            "two requests share one instance_key, so they cannot be told apart",
            instance_key=key,
        ))
    if not ordered:
        problems.append(err.planner_error(
            err.EMPTY_PLAN_REQUEST, "a plan needs at least one device",
            node_id=node_id,
        ))
    if len(ordered) > _MAX_PLAN_DEVICES:
        # Answered from the pin count rather than the cap, because that is the
        # true reason: the board ran out of connections long before this.
        usable = sum(
            1 for entry in board["pins"]
            if board_model.is_standard_available(entry, runtime_facts)
        )
        problems.append(err.planner_error(
            err.RESOURCE_EXHAUSTED,
            f"this board cannot host {len(ordered)} devices; {usable} usable "
            f"connections exist",
            board_profile_id=board["board_profile_id"],
            requested=len(ordered), available=usable, limit=_MAX_PLAN_DEVICES,
        ))
    if problems:
        raise err.PlannerRefusal(problems)

    accepted = []
    for request in ordered:
        recipe, provenance, request_problems = _validate_request(
            request, detected_types,
        )
        problems += request_problems
        if request_problems:
            continue
        accepted.append({
            "instance_key": request["instance_key"],
            "recipe": recipe,
            "provenance": provenance,
            "settings": dict(request.get("operational_settings") or {}),
        })
    if problems:
        raise err.PlannerRefusal(problems)

    problems += _compatibility_conflicts(accepted)
    if problems:
        raise err.PlannerRefusal(problems)

    # Device ids: allocated by the hub, never chosen by the user in Standard
    # Mode, and preserved from an existing plan where they still fit so that
    # adding one sensor does not rename the ones already installed.
    preserved = _preserved_device_ids(previous_plan, accepted)
    device_ids = allocate_device_ids(
        [(entry["instance_key"], entry["recipe"]["device_type"])
         for entry in accepted],
        preserved=preserved,
    )
    for entry in accepted:
        entry["device_id"] = device_ids[entry["instance_key"]]

    problems += _i2c_conflicts([
        {
            "instance_key": entry["instance_key"],
            "device_id": entry["device_id"],
            "recipe": entry["recipe"],
            "standard_address": entry["recipe"]["i2c_addresses"][0],
        }
        for entry in accepted
        if entry["recipe"]["interface"] == recipe_model.I2C
        and entry["recipe"]["i2c_addresses"]
    ])
    if problems:
        raise err.PlannerRefusal(problems)

    allocation, problems = _allocate(
        board, runtime_facts, accepted, previous_plan,
    )
    if problems:
        raise err.PlannerRefusal(problems)

    plan = _build_plan(
        node_id=node_id, board=board,
        board_identity_source=board_identity_source,
        accepted=accepted, allocation=allocation,
    )

    problems = _validate_projection(plan, board, runtime_facts, power_policy)
    if problems:
        raise err.PlannerRefusal(problems)
    return plan


def _preserved_device_ids(previous_plan, accepted):
    """Device ids from an existing plan, for instances that are unchanged.

    Keyed on instance_key AND recipe: a slot that now holds different hardware
    is a different device, and inheriting the old id would attach the new
    probe's readings to the old one's history.
    """
    if not previous_plan:
        return {}
    recipes = {entry["instance_key"]: entry["recipe"]["recipe_id"]
               for entry in accepted}
    return {
        device["instance_key"]: device["device_id"]
        for device in previous_plan.get("devices", [])
        if recipes.get(device["instance_key"]) == device["recipe_id"]
    }


def _previous_gpios(previous_plan):
    """{(instance_key, role): gpio} from an existing plan."""
    if not previous_plan:
        return {}
    found = {}
    for device in previous_plan.get("devices", []):
        for entry in device["resolved_terminals"]:
            target = entry["target"]
            if target["kind"] == "gpio":
                found[(device["instance_key"], target["role"])] = target["gpio"]
    return found


def _allocate(board, runtime_facts, accepted, previous_plan):
    """Reserve every exclusive resource the accepted devices need."""
    problems = []
    pin_map = as_map(board["pins"])
    previous = _previous_gpios(previous_plan)
    requirements = []

    for entry in accepted:
        recipe = entry["recipe"]
        seen_kinds = set()
        for requirement in recipe["resource_requirements"]:
            kind = requirement["kind"]
            if kind not in EXCLUSIVE_POOLS:
                continue
            if kind in seen_kinds:
                # No Alpha recipe asks for two of one exclusive kind, and the
                # terminal bindings could not say which is which if one did.
                problems.append(err.planner_error(
                    err.INVALID_RECIPE_CONTRACT,
                    f"recipe requires two {kind} resources, which its terminal "
                    f"bindings cannot distinguish",
                    instance_key=entry["instance_key"],
                    recipe_id=recipe["recipe_id"], resource=kind,
                ))
                continue
            seen_kinds.add(kind)
            candidates = _candidates(
                board, pin_map, runtime_facts, kind, requirement,
            )
            if not candidates:
                problems.append(err.planner_error(
                    err.RESOURCE_UNAVAILABLE,
                    f"this board exposes no pin that can serve as {kind}",
                    instance_key=entry["instance_key"],
                    recipe_id=recipe["recipe_id"], resource=kind,
                    board_profile_id=board["board_profile_id"],
                ))
                continue
            keep = previous.get((entry["instance_key"], kind))
            requirements.append({
                "instance_key": entry["instance_key"],
                "device_id": entry["device_id"],
                "recipe_id": recipe["recipe_id"],
                "kind": kind,
                "candidates": candidates,
                # A previous allocation that is still valid on this board.
                "pinned": keep if keep in candidates else None,
            })

    if problems:
        return None, problems

    # Two installed devices cannot legitimately hold one pin, so a duplicate
    # means the previous plan no longer describes reality. Both are released
    # to the search rather than one being picked arbitrarily.
    claimed: dict[int, int] = {}
    for requirement in requirements:
        if requirement["pinned"] is not None:
            claimed[requirement["pinned"]] = claimed.get(
                requirement["pinned"], 0) + 1
    for requirement in requirements:
        if requirement["pinned"] is not None and claimed[requirement["pinned"]] > 1:
            requirement["pinned"] = None

    reserved = {r["pinned"] for r in requirements if r["pinned"] is not None}
    free = [r for r in requirements if r["pinned"] is None]

    # Most constrained first, then scarcest class, then the client's own
    # ordering. Every tie-break is stated; none depends on iteration order.
    free.sort(key=lambda r: (
        len(r["candidates"]), _KIND_RANK[r["kind"]], r["instance_key"],
    ))

    # One matching answers both questions: whether every device can be placed,
    # and — when it cannot — exactly which of them are competing for too few
    # pins. Deriving the refusal from the same matching that failed is what
    # keeps the two from ever telling different stories.
    adjacency = _adjacency(free, reserved)
    holder_of = _maximum_matching(adjacency)
    if len(holder_of) < len(free):
        # Reported over the requirements that could not be placed, against the
        # pins actually left to them. A device already wired to a pin is not
        # competing for one.
        return None, [_exhaustion(board, free, adjacency, holder_of, reserved)]
    chosen = _canonical_assignment(adjacency, holder_of)

    resolved = {id(r): r["pinned"] for r in requirements if r["pinned"] is not None}
    for index, requirement in enumerate(free):
        resolved[id(requirement)] = chosen[index]

    allocation = {}
    for requirement in requirements:
        gpio = resolved[id(requirement)]
        pin = pin_map[str(gpio)]
        allocation[(requirement["instance_key"], requirement["kind"])] = (
            gpio_target(gpio, pin["label"], requirement["kind"])
        )
    return allocation, []


def _oversubscribed(adjacency, holder_of):
    """The devices that genuinely have nowhere left to go.

    Hall's theorem, in its deficiency form: once a maximum matching is fixed,
    the requirements reachable from an unplaced one by alternating steps form a
    set whose entire pin supply is smaller than the set itself. That set is the
    honest answer to "what ran out" — and it is the only answer that stays true
    when the shortage spans two resource classes competing for shared pins.

    Counting per class cannot say that. Sixteen float switches and four soil
    probes on a DevKit fit no board with twenty usable pins, yet neither class
    is short on its own: the report would have named a resource with sixteen
    requests and sixteen candidate pins and left the user re-reading a number
    that said their request should have worked.
    """
    placed = set(holder_of.values())

    # Everything an unplaced requirement can reach by taking a candidate pin
    # and then displacing whoever currently holds it.
    reached_requirements = {
        index for index in range(len(adjacency)) if index not in placed
    }
    reached_pins: set[int] = set()
    frontier = list(reached_requirements)
    while frontier:
        for gpio in adjacency[frontier.pop()]:
            if gpio in reached_pins:
                continue
            reached_pins.add(gpio)
            holder = holder_of.get(gpio)
            if holder is not None and holder not in reached_requirements:
                reached_requirements.add(holder)
                frontier.append(holder)

    return sorted(reached_requirements), sorted(reached_pins)


def _exhaustion(board, requirements, adjacency, holder_of, reserved):
    """Name the devices that actually ran out of pins, and the pins they share.

    "No plan exists" is true and useless. What the user has to act on is which
    of their devices are competing, and how many connections really exist for
    them.
    """
    indexes, supply = _oversubscribed(adjacency, holder_of)
    short = [requirements[index] for index in indexes]

    by_kind: dict[str, int] = {}
    for requirement in short:
        by_kind[requirement["kind"]] = by_kind.get(requirement["kind"], 0) + 1
    # One class still leads the report, because a single class running out is
    # the ordinary case and naming it is more use than naming a set of one.
    dominant = min(by_kind, key=lambda kind: (-by_kind[kind], _KIND_RANK[kind]))
    kinds = sorted(by_kind, key=lambda kind: _KIND_RANK[kind])

    context = {
        "board_profile_id": board["board_profile_id"],
        "resource": dominant,
        "resources": kinds,
        "requested": len(short),
        "available": len(supply),
        "requesting": sorted({r["instance_key"] for r in short}),
        "recipes": sorted({r["recipe_id"] for r in short}),
        "candidate_gpios": supply,
    }
    if reserved:
        # Otherwise the supply looks inexplicably small: those pins exist, and
        # they are held by sensors that are already wired up.
        context["reserved_gpios"] = sorted(reserved)

    resource = dominant if len(kinds) == 1 else "these"
    return err.planner_error(
        err.RESOURCE_EXHAUSTED,
        f"this board cannot host {len(short)} devices needing {resource}; "
        f"{len(supply)} suitable pins exist",
        **context,
    )


# ── Plan assembly ──────────────────────────────────────────────


def _build_plan(*, node_id, board, board_identity_source, accepted,
                allocation):
    pin_map = as_map(board["pins"])
    facts = []

    bus_lines = None
    if board["i2c_sda_pin"] is not None and board["i2c_scl_pin"] is not None:
        sda = pin_map[str(board["i2c_sda_pin"])]
        scl = pin_map[str(board["i2c_scl_pin"])]
        bus_lines = {
            "sda": bus_line(sda["gpio"], sda["label"]),
            "scl": bus_line(scl["gpio"], scl["label"]),
        }

    devices = []
    bus_members = []
    net_members: dict[str, list] = {}
    net_specs: dict[str, dict] = {}

    for entry in accepted:
        recipe = entry["recipe"]
        device_id = entry["device_id"]
        instance_key = entry["instance_key"]
        supply_rail = recipe["supply_rail"]

        resolved = []
        for terminal in recipe["terminals"]:
            binding = terminal["binding"]
            target = None

            if binding == recipe_model.BIND_NOT_CONNECTED:
                target = not_connected_target(terminal["binding_reason"])
            elif binding == recipe_model.BIND_MODULE_LOCAL:
                target = module_local_target(terminal["binding_reason"])
            elif binding == recipe_model.BIND_SUPPLY:
                rail = _rail(board, supply_rail)
                net_specs[supply_rail] = {
                    "kind": NET_POWER, "rail": rail,
                }
                net_members.setdefault(supply_rail, []).append(
                    net_member(instance_key, device_id, terminal["label"]))
                target = shared_net_target(
                    supply_rail, NET_POWER, supply_rail, rail["labels"])
            elif binding == recipe_model.BIND_GROUND:
                rail = _rail(board, "gnd")
                net_specs[GROUND_NET_ID] = {"kind": NET_GROUND, "rail": rail}
                net_members.setdefault(GROUND_NET_ID, []).append(
                    net_member(instance_key, device_id, terminal["label"]))
                target = shared_net_target(
                    GROUND_NET_ID, NET_GROUND, "gnd", rail["labels"])
            elif binding in (recipe_model.BIND_I2C_SDA, recipe_model.BIND_I2C_SCL):
                line = "sda" if binding == recipe_model.BIND_I2C_SDA else "scl"
                target = shared_bus_line_target(
                    I2C_BUS_ID, line,
                    bus_lines[line]["gpio"], bus_lines[line]["board_label"])
            else:
                target = allocation[
                    (instance_key, recipe_model.BINDING_RESOURCE[binding])
                ]

            resolved.append({
                "terminal": terminal["label"],
                "alt_labels": list(terminal["alt_labels"]),
                "role": terminal["role"],
                "binding": binding,
                "required": terminal["required"],
                "note": terminal["note"],
                "target": target,
            })

        if recipe["interface"] == recipe_model.I2C and recipe["i2c_addresses"]:
            bus_members.append(bus_member(
                instance_key, device_id,
                recipe["i2c_addresses"][0], recipe["i2c_addresses"]))

        measurement_ids = derive_measurement_ids(
            device_id, recipe["device_type"]) or []
        provides = [
            {**provided, "measurement_id": measurement_id}
            for provided, measurement_id in zip(
                recipe["provides"], measurement_ids, strict=True)
        ]
        if len(provides) > 1:
            facts.append(planner_fact(
                FACT_MULTI_OUTPUT_DEVICE, device_id=device_id,
                measurements=[p["measurement"] for p in provides]))

        devices.append({
            "instance_key": instance_key,
            "device_id": device_id,
            "recipe_id": recipe["recipe_id"],
            "recipe_version": recipe["recipe_version"],
            "device_type": recipe["device_type"],
            "display_name": recipe["display_name"],
            "beginner_label": recipe["beginner_label"],
            "interface": recipe["interface"],
            "match_provenance": entry["provenance"],
            "provides": provides,
            "resolved_terminals": resolved,
            "external_parts": _resolve_parts(
                recipe, instance_key, device_id, resolved, board),
        })

    devices.sort(key=lambda d: d["device_id"])

    buses = []
    if bus_members:
        buses.append(shared_bus(I2C_BUS_ID, BUS_I2C, bus_lines, bus_members))
        if len(bus_members) > 1:
            facts.append(planner_fact(
                FACT_I2C_BUS_SHARED, bus_id=I2C_BUS_ID,
                devices=sorted(m["device_id"] for m in bus_members)))

    nets = []
    for net_id in sorted(net_specs):
        spec = net_specs[net_id]
        rail = spec["rail"]
        net = shared_net(net_id, spec["kind"], rail["rail"], rail["labels"],
                         rail["pin_count"], net_members[net_id])
        nets.append(net)
        if net["distribution_required"]:
            # A branch, not exhaustion. Rails are electrically shareable; what
            # is finite is holes in the header, and the guide decides how to
            # split them.
            facts.append(planner_fact(
                FACT_POWER_DISTRIBUTION_REQUIRED, net_id=net_id,
                fanout=net["fanout"], board_pin_count=net["board_pin_count"]))

    # Nothing here records that a previous plan was consulted. Preservation
    # changes which pin is picked, and once picked the plan must be byte-
    # identical to the same plan reached without a hint — otherwise "replanning
    # an unchanged node changes nothing" stops being checkable.
    facts.sort(key=lambda f: (f["code"], serialize_canonical(f["context"])))

    config_devices, config_intervals = _project_config(accepted, allocation)

    return {
        "plan_schema_version": PLAN_SCHEMA_VERSION,
        "planner_version": PLANNER_VERSION,
        "planner_mode": STANDARD_MODE,
        "node_id": node_id,
        "board": {
            "board_profile_id": board["board_profile_id"],
            "board_identity_source": board_identity_source,
            "display_name": board["display_name"],
            "reference_layout": board["reference_layout"],
        },
        "devices": devices,
        "shared_buses": buses,
        "shared_nets": nets,
        "config_devices": config_devices,
        "config_intervals": config_intervals,
        "planner_facts": facts,
    }


def _resolve_parts(recipe, instance_key, device_id, resolved, board):
    """Turn the recipe's external parts into placements a guide can draw."""
    by_terminal = {entry["terminal"]: entry for entry in resolved}
    parts = []
    for part in recipe["external_parts"]:
        endpoints = []
        for endpoint in part["between"]:
            if endpoint["kind"] == recipe_model.PART_TERMINAL:
                terminal = by_terminal[endpoint["terminal"]]
                endpoints.append(part_endpoint_terminal(
                    instance_key, device_id, terminal["terminal"],
                    terminal["target"]))
            else:
                net = endpoint["net"]
                net_id = GROUND_NET_ID if net == recipe_model.GROUND else net
                kind = NET_GROUND if net == recipe_model.GROUND else NET_POWER
                rail = _rail(board, "gnd" if net == recipe_model.GROUND else net)
                endpoints.append(part_endpoint_net(
                    net_id, kind, rail["rail"], rail["labels"]))
        parts.append(resolved_external_part(
            part["part_id"], part["description"], part["required"],
            part["placement"], endpoints))
    return parts


def _project_config(accepted, allocation):
    """The planner-owned half of the node config.

    Built from the recipe's device type, the resolved pin and the recipe's
    typed config defaults — and from nothing else. No recipe id, no match
    method, no visual profile: the node needs a driver and a pin, and every
    additional field is provenance leaking onto a device that cannot use it.
    """
    devices = {}
    intervals = {}
    for entry in accepted:
        recipe = entry["recipe"]
        device_id = entry["device_id"]

        pin = None
        for requirement in recipe["resource_requirements"]:
            target = allocation.get((entry["instance_key"], requirement["kind"]))
            if target is not None:
                pin = target["gpio"]
                break

        config = {"type": recipe["device_type"], "pin": pin, "rom": None}
        params = dict(recipe["config_defaults"]["params"])
        if params:
            config["params"] = params
        devices[device_id] = config
        intervals[device_id] = entry["settings"].get(
            "interval_seconds", DEFAULT_INTERVAL_SECONDS)
    return devices, intervals


def _validate_projection(plan, board, runtime_facts, power_policy):
    """Run the plan through its own checks AND the real config validator.

    Planner validation is additive; the runtime config validator stays
    authoritative for config shape. Keeping two independent copies of the
    rules is how a planner starts emitting configs the apply path rejects,
    which the user would meet as a failure after they had already wired
    everything up.
    """
    problems = []
    pin_map = board_model.project_pin_map(as_map(board["pins"]), runtime_facts)

    for problem in validate_plan(plan, pin_map):
        problems.append(err.planner_error(
            err.CONFIG_PROJECTION_INVALID, problem, node_id=plan["node_id"]))

    config_errors = validate_config(
        {
            "power_policy": power_policy,
            "devices": plan["config_devices"],
            "intervals": plan["config_intervals"],
        },
        has_camera=bool(board["has_camera"]),
        psram_size=1 if runtime_facts.get("has_psram") else 0,
        pin_map=pin_map,
        runtime_facts=runtime_facts,
    )
    for problem in config_errors:
        # Only the parts of the body the planner actually produced. Power
        # signals, the battery curve and the camera belong to the caller, and
        # they are validated in full on the apply path — reporting a missing
        # battery divider here would blame the wiring plan for a field it has
        # no business setting.
        if not problem["field"].startswith(("devices", "intervals")):
            continue
        # An interval the node would reject is an operational setting problem,
        # not a wiring one, and telling the user "the plan is invalid" would
        # point them at their hardware instead of at the number they chose.
        code = (err.INVALID_OPERATIONAL_SETTING
                if problem["field"].startswith("intervals.")
                else err.CONFIG_PROJECTION_INVALID)
        problems.append(err.planner_error(
            code, problem["message"], field=problem["field"],
            config_error=problem["code"], power_policy=power_policy))
    return problems

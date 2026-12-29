"""SensorRecipe semantics — what hardware NodeGarden understands, and on what terms.

A SensorRecipe answers exactly one question:

    "What physical hardware class does NodeGarden understand and support for
     this measurement?"

BoardProfile answers "what resources does this board expose?". The future
WiringPlanner matches the two. Keeping the layers apart is the whole point:
the moment a recipe knows a GPIO number, sensor identity is back inside board
truth and the pin table starts drifting again.


A recipe is a COMPATIBILITY CLASS, not a manufacturer SKU
---------------------------------------------------------
``ph_gravity_v2_compatible`` is not "the DFRobot Gravity pH V2". It is the
class of hardware NodeGarden can drive on that wiring and that calibration
contract: the original board, a known clone, and the unbranded board that
arrived in a bag with no documentation are all the same recipe, because the
node cannot tell them apart and does not need to.

The alternative — one recipe per seller — is unbuildable (there is no bottom
to that list) and dishonest (it implies NodeGarden verified a specific listing
that it never saw). Manufacturer products therefore appear as
``reference_hardware``: evidence and examples beneath the class, never its
identity.

Visual similarity is not electrical proof, so a recipe carries both:
  - ``reference_hardware``  — what NodeGarden actually qualified against
  - ``identification``      — structured hints a beginner can match by eye

which lets the product say "this looks compatible with the standard recipe"
without ever claiming "this is definitely that exact product".


Support level vs qualification vs detection — three separate facts
------------------------------------------------------------------
Conflating these is how "a driver exists" becomes "we recommend this hardware".

  SUPPORT LEVEL   Does NodeGarden recommend and plan this?
  QUALIFICATION   How well has NodeGarden actually established the hardware?
  DETECTION       Can NodeGarden positively recognise it at runtime?

A device can be perfectly detectable and still not Standard (BMP280), and
perfectly Standard while being physically undetectable (any analog probe).


Usage constraints vs compatibility constraints
-----------------------------------------------
Also deliberately separate, and deliberately NOT ``warnings: string[]``:

  USAGE         a property of ONE recipe          "keep the electronics dry"
  COMPATIBILITY a relationship BETWEEN recipes    "pH and EC excitation fight"

Flattening both into prose makes the second one unenforceable — a planner can
act on a structured constraint and cannot act on a sentence.


Recipe versioning
-----------------
Identity is ``recipe_id`` + ``recipe_version``. Bump the version when a change
alters what the user must physically do or what a stored match means:

  BUMP    physical wiring changed; a required external part was added, removed
          or re-specified; the interpretation contract changed (calibration
          became scaling, canonical unit changed); compatibility meaning
          changed (a new blocking constraint, a changed compatibility tag).
  DO NOT  copy fixes, typos, added identification hints, added reference
          hardware, added non-blocking usage notes.

The rule exists because a persisted WiringPlan will carry
``recipe_id`` + ``recipe_version`` as provenance. A version bump is a claim
that the recorded plan may no longer describe what is physically installed;
spending it on a typo makes that signal worthless.
"""

from __future__ import annotations

# ── Support levels ─────────────────────────────────────────────
#
# STANDARD       NodeGarden recommends it; Standard Mode may plan it
#                automatically; the future WiringGuide can represent it.
# DETECTED_ONLY  The runtime supports it and NodeGarden honours it when
#                discovery finds it — but Standard Mode never proposes it.
# PRO            The runtime may carry it; there is no guided Standard recipe.
# UNSUPPORTED    No honest runtime path exists today.

STANDARD = "standard"
DETECTED_ONLY = "detected_only"
PRO = "pro"
UNSUPPORTED = "unsupported"

SUPPORT_LEVELS = (STANDARD, DETECTED_ONLY, PRO, UNSUPPORTED)

# Levels whose device_type must exist in the runtime taxonomy. A PRO or
# UNSUPPORTED slot may describe hardware no driver handles yet; a STANDARD or
# DETECTED_ONLY one may not.
RUNTIME_BACKED_LEVELS = (STANDARD, DETECTED_ONLY)


# ── Hardware qualification ─────────────────────────────────────
#
# QUALIFIED  concrete reference hardware was established for this class.
# PENDING    the class is architecturally real, the reference hardware is not
#            yet qualified. Anything derived from it must say so.

QUALIFIED = "qualified"
PENDING_REFERENCE_QUALIFICATION = "pending_reference_qualification"
NOT_APPLICABLE = "not_applicable"

QUALIFICATION_STATES = (QUALIFIED, PENDING_REFERENCE_QUALIFICATION,
                        NOT_APPLICABLE)


# ── Detection ──────────────────────────────────────────────────
#
# What is PHYSICALLY possible for this hardware class:
#   IDENTIFIED    positive identification (an I2C chip-ID register)
#   BUS_PRESENCE  the device announces itself on a bus but cannot be named
#   UNDETECTABLE  no bus, no identity — an analog probe or a passive contact
#
# ``detection_reported`` is the separate, harsher fact: whether NodeGarden's
# CURRENT discovery actually surfaces it. BH1750 ACKs on the I2C scan and is
# then dropped; DS18B20's OneWire array is hardcoded empty. Modelling the
# possibility as if it were the practice is how a UI ends up waiting forever
# for a detection that never arrives.

IDENTIFIED = "identified"
BUS_PRESENCE = "bus_presence"
UNDETECTABLE = "undetectable"

DETECTION_MODES = (IDENTIFIED, BUS_PRESENCE, UNDETECTABLE)


# ── Interfaces and resources ───────────────────────────────────

I2C = "i2c"
ONEWIRE = "onewire"
ANALOG = "analog"
DIGITAL = "digital"

INTERFACES = (I2C, ONEWIRE, ANALOG, DIGITAL)

# Planner-facing resource kinds. These name what a recipe needs from a board;
# the planner (next pass) is what turns them into GPIOs.
ADC_INPUT = "adc_input"
DIGITAL_INPUT = "digital_input"
ONEWIRE_BUS = "onewire_bus"
I2C_BUS = "i2c_bus"
SUPPLY = "supply"
GROUND = "ground"

RESOURCE_KINDS = (ADC_INPUT, DIGITAL_INPUT, ONEWIRE_BUS, I2C_BUS, SUPPLY,
                  GROUND)

# EXCLUSIVE  the resource is consumed; nothing else may have it.
# SHARED     other devices may hang off the same resource (the I2C bus, a
#            power rail, ground).
EXCLUSIVE = "exclusive"
SHARED = "shared"

SHARING_MODES = (EXCLUSIVE, SHARED)


# ── Supply rails ───────────────────────────────────────────────
#
# Every Standard recipe qualified so far runs at 3V3. That is a fact about
# THESE recipes, not a law of NodeGarden: a future qualified recipe may
# legitimately need 5V, and there is deliberately no validator forbidding it.
# The rail vocabulary matches BoardProfile.power_rails so a planner can match
# a requirement to an actual header pin.

RAIL_3V3 = "3v3"
RAIL_5V = "5v"

SUPPLY_RAILS = (RAIL_3V3, RAIL_5V)


# ── Terminal roles ─────────────────────────────────────────────

POWER = "power"
GROUND_TERMINAL = "ground"
SIGNAL = "signal"
BUS_DATA = "bus_data"
BUS_CLOCK = "bus_clock"
ADDRESS_SELECT = "address_select"
UNUSED = "unused"

TERMINAL_ROLES = (POWER, GROUND_TERMINAL, SIGNAL, BUS_DATA, BUS_CLOCK,
                  ADDRESS_SELECT, UNUSED)


# ── Terminal bindings ──────────────────────────────────────────
#
# The role above is what the terminal IS on the module. The binding is what it
# must be WIRED TO, and it exists because a planner that reads meaning out of a
# printed label is guessing. "A" means analog output on the pH board, "A4" is a
# pin name on a FireBeetle, and "SDA" is silkscreened on boards that have no
# I2C bus at all. Matching those strings would be a second, undeclared
# hardware authority hiding inside the planner.
#
# Each binding except the last two names a resource the recipe must actually
# declare — see BINDING_RESOURCE. That is what stops a recipe from asking for
# an ADC connection it never reserved.
#
#   NOT_CONNECTED  the terminal is visible on the module and Standard Mode
#                  deliberately leaves it alone (BME280 SDO, BH1750 ADDR).
#   MODULE_LOCAL   the terminal connects to something on the module itself,
#                  never to the node (the pH board's BNC socket). Distinct
#                  from NOT_CONNECTED: something IS plugged in there, it just
#                  is not a node wire, and a guide that called it unconnected
#                  would be telling the user to leave the electrode off.

BIND_SUPPLY = "supply"
BIND_GROUND = "ground"
BIND_ADC_INPUT = "adc_input"
BIND_DIGITAL_INPUT = "digital_input"
BIND_ONEWIRE_DATA = "onewire_data"
BIND_I2C_SDA = "i2c_sda"
BIND_I2C_SCL = "i2c_scl"
BIND_NOT_CONNECTED = "not_connected"
BIND_MODULE_LOCAL = "module_local"

TERMINAL_BINDINGS = (BIND_SUPPLY, BIND_GROUND, BIND_ADC_INPUT,
                     BIND_DIGITAL_INPUT, BIND_ONEWIRE_DATA, BIND_I2C_SDA,
                     BIND_I2C_SCL, BIND_NOT_CONNECTED, BIND_MODULE_LOCAL)

# Which resource requirement a binding consumes. A binding absent from this
# map connects to nothing on the board and therefore reserves nothing.
BINDING_RESOURCE = {
    BIND_SUPPLY: SUPPLY,
    BIND_GROUND: GROUND,
    BIND_ADC_INPUT: ADC_INPUT,
    BIND_DIGITAL_INPUT: DIGITAL_INPUT,
    BIND_ONEWIRE_DATA: ONEWIRE_BUS,
    BIND_I2C_SDA: I2C_BUS,
    BIND_I2C_SCL: I2C_BUS,
}

# Bindings that mean "no node wire attaches here".
UNWIRED_BINDINGS = (BIND_NOT_CONNECTED, BIND_MODULE_LOCAL)


# ── Match provenance ───────────────────────────────────────────
#
# Why do we believe THIS user's hardware belongs to this recipe? Separate from
# how well the recipe itself is qualified — see RECIPE QUALIFICATION above.
#
# There is deliberately no confidence percentage. A number like "82% match"
# would be invented: nothing measures it, nothing can validate it, and it
# would license the UI to claim certainty it does not have. The method IS the
# provenance.
#
# Three of the four are EVIDENCE that a physical device was matched to this
# recipe. ``custom`` is not: it means the hardware is user-defined and was
# never matched to anything. That distinction is load-bearing now that a
# planner acts on it — see STANDARD_MATCH_METHODS in provenance.py.

AUTO_DETECTED = "auto_detected"
EXACT_REFERENCE = "exact_reference"
VISUAL_MATCH = "visual_match"
CUSTOM = "custom"

MATCH_METHODS = (AUTO_DETECTED, EXACT_REFERENCE, VISUAL_MATCH, CUSTOM)


# ── Reference hardware roles ───────────────────────────────────

VERIFIED_REFERENCE = "verified_reference"
DOCUMENTED_EXAMPLE = "documented_example"

REFERENCE_ROLES = (VERIFIED_REFERENCE, DOCUMENTED_EXAMPLE)


# ── Constructors ───────────────────────────────────────────────


def terminal(label, role, *, binding, alt_labels=(), required=True,
             binding_reason=None, note=None):
    """One terminal as PRINTED on the module the user is holding.

    ``alt_labels`` matters more than it looks: the same pad is silkscreened
    VCC on one board and VIN on the next, and a guide that names only one of
    them sends the user looking for a label that is not there.

    ``binding`` is the machine-readable half: what this pad must be wired to,
    stated structurally so a planner never has to interpret the label. See
    TERMINAL_BINDINGS.

    ``required=False`` marks a terminal that exists on the module but stays
    unconnected in Standard Mode (BME280's SDO/CSB, BH1750's ADDR). Omitting
    them entirely would be worse: the user can see them, and an instruction
    that ignores visible pins reads as an incomplete instruction.
    """
    if role not in TERMINAL_ROLES:
        raise ValueError(f"unknown terminal role: {role}")
    if binding not in TERMINAL_BINDINGS:
        raise ValueError(f"unknown terminal binding: {binding}")
    if binding in UNWIRED_BINDINGS and not binding_reason:
        raise ValueError(f"terminal {label}: {binding} needs a binding_reason")
    return {
        "label": label,
        "alt_labels": list(alt_labels),
        "role": role,
        "binding": binding,
        "binding_reason": binding_reason,
        "required": required,
        "note": note,
    }


# ── External part placement ────────────────────────────────────
#
# Where a part physically goes, structurally. The prose in ``placement`` is
# what a person reads; ``between`` is what a WiringGuide can draw without
# parsing English out of the catalog.

PART_TERMINAL = "sensor_terminal"
PART_NET = "shared_net"

PART_ENDPOINT_KINDS = (PART_TERMINAL, PART_NET)


def part_terminal(label):
    """One endpoint of an external part: a terminal on THIS recipe's module."""
    return {"kind": PART_TERMINAL, "terminal": label}


def part_net(net):
    """One endpoint of an external part: a shared electrical net.

    ``net`` uses the supply-rail vocabulary plus ``gnd``, so the planner can
    resolve it against the board's actual rails rather than against a string
    someone typed into a sentence.
    """
    if net not in SUPPLY_RAILS + (GROUND,):
        raise ValueError(f"unknown external part net: {net}")
    return {"kind": PART_NET, "net": net}


def external_part(part_id, description, *, placement, between, required=True):
    """A component that is not on the module and not on the board.

    The DS18B20 pull-up is the reason this field exists: it is required, the
    firmware does not substitute for it, and a user who does not fit it gets
    read failures with no indication why.

    ``between`` is the structured placement — a pair of endpoints from
    ``part_terminal`` / ``part_net``. It exists because the future WiringGuide
    has to render the resistor across two specific, already-resolved points,
    and re-deriving those from the prose would make the guide a parser.
    """
    endpoints = list(between)
    if len(endpoints) != 2:
        raise ValueError(f"{part_id}: 'between' needs exactly two endpoints")
    for endpoint in endpoints:
        if endpoint.get("kind") not in PART_ENDPOINT_KINDS:
            raise ValueError(f"{part_id}: unknown endpoint {endpoint!r}")
    return {
        "part_id": part_id,
        "description": description,
        "placement": placement,
        "between": endpoints,
        "required": required,
    }


# Every key a resource requirement may carry. Deliberately closed: a
# requirement describes what the BOARD must be able to do, and the moment it is
# allowed arbitrary keys, driver settings start arriving through it — which is
# exactly the confusion ``config_defaults`` below exists to end.
#
#   requires_internal_pull_up  the GPIO must have an internal pull-up. A
#                              passive dry contact drives nothing, so on a pin
#                              with no pull resistor (GPIO34-39) the input
#                              floats and reports noise. This is a board
#                              capability question, not a driver setting.
RESOURCE_PARAM_KEYS = ("requires_internal_pull_up",)


def resource(kind, *, sharing=EXCLUSIVE, rail=None, params=None, note=None):
    """One planner-facing requirement: what this recipe needs from a board."""
    if kind not in RESOURCE_KINDS:
        raise ValueError(f"unknown resource kind: {kind}")
    if sharing not in SHARING_MODES:
        raise ValueError(f"unknown sharing mode: {sharing}")
    if kind == SUPPLY and rail not in SUPPLY_RAILS:
        raise ValueError(f"supply resource needs a known rail, got {rail!r}")
    for key in dict(params or {}):
        if key not in RESOURCE_PARAM_KEYS:
            raise ValueError(
                f"{kind}: {key!r} is not a board resource requirement. "
                f"Driver settings belong in config_defaults."
            )
    return {
        "kind": kind,
        "sharing": sharing,
        "rail": rail,
        "params": dict(params or {}),
        "note": note,
    }


# ── Config defaults ────────────────────────────────────────────
#
# The correction this model exists for. A float switch needs two different
# things and they were previously one dict:
#
#   RESOURCE REQUIREMENT   the GPIO must have an internal pull-up
#                          -> constrains WHICH pin the planner may pick
#   CONFIG DEFAULT         the firmware should receive pull=up, inverted=false
#                          -> constrains what the node is TOLD, nothing else
#
# ``inverted: false`` is the clearest case: no board on earth is more or less
# able to host it. Reading it as a resource requirement would have let a driver
# setting silently participate in pin selection.
#
# Closed key set on purpose. This is a projection onto the frozen device config
# contract, not a place to park hardware notes — see
# nodegarden.onboarding.config_validator for what the runtime actually accepts.
CONFIG_DEFAULT_PARAM_KEYS = ("pull", "inverted")

# Device-level config fields the Recipe/Planner owns outright. A config default
# naming one of these would let the catalog reach past the planner and choose a
# pin. ``params`` is deliberately absent: it is the legitimate container, and
# what may go inside it is closed by CONFIG_DEFAULT_PARAM_KEYS above.
PLANNER_OWNED_CONFIG_KEYS = ("pin", "type", "rom")


def config_defaults(*, params=None):
    """What the firmware should be told about this device, before the planner
    resolves a single pin.

    Returns the runtime projection only. Everything physical — the pin, the
    device type, the bus — comes from the planner and never from here.
    """
    values = dict(params or {})
    for key in values:
        if key not in CONFIG_DEFAULT_PARAM_KEYS:
            raise ValueError(
                f"{key!r} is not a runtime device param. config_defaults is a "
                f"projection onto the device config contract, not a bag."
            )
    return {"params": values}


def reference_hardware(manufacturer, model, role, *, note=None):
    """Evidence, not identity.

    No purchase links and no prices: both rot, and both turn a compatibility
    class into a shopping recommendation for one seller.
    """
    if role not in REFERENCE_ROLES:
        raise ValueError(f"unknown reference role: {role}")
    return {
        "manufacturer": manufacturer,
        "model": model,
        "role": role,
        "note": note,
    }


def identification(*, visual_profile, recognition, connectors=(),
                   terminal_patterns=(), form_factor=None):
    """Beginner-visible matching help for the future Hardware Step.

    Structured rather than prose so the UI can render "does yours have a BNC
    connector?" as an answerable question. ``visual_profile`` is the stable
    key a future illustration hangs off; nothing here asserts a clone's exact
    appearance, because that is not knowable.
    """
    return {
        "visual_profile": visual_profile,
        "form_factor": form_factor,
        "connectors": list(connectors),
        "terminal_patterns": list(terminal_patterns),
        "recognition": recognition,
    }


def usage_constraint(code, note):
    """A property of ONE recipe: how this hardware should and should not be used."""
    return {"code": code, "note": note}


BLOCKED = "blocked"
DISCOURAGED = "discouraged"

STANDARD_POLICIES = (BLOCKED, DISCOURAGED)


def compatibility_constraint(with_category, standard_policy, reason_code,
                             *, note=None):
    """A relationship between this recipe and a CATEGORY of other recipes.

    Structured because the planner has to act on it. ``with_category`` matches
    against another recipe's ``compatibility_tags``, so a new conductivity
    recipe inherits the pH conflict by carrying the tag — it does not have to
    be listed by name anywhere.

    This is intentionally the smallest model that expresses the one real
    constraint Alpha has. It is not a rules engine, and should not become one
    until a second constraint actually exists.
    """
    if standard_policy not in STANDARD_POLICIES:
        raise ValueError(f"unknown standard policy: {standard_policy}")
    return {
        "with_category": with_category,
        "standard_policy": standard_policy,
        "reason_code": reason_code,
        "note": note,
    }


def provided(measurement, output=None):
    """One measurement this recipe delivers, bound to a runtime output.

    ``output`` is the ``id_prefix`` of the matching entry in DEVICE_OUTPUTS —
    None for a single-output device, where the measurement_id IS the device_id.
    Binding to the output rather than the device is what makes a multi-output
    recipe checkable: BME280 must claim all three of its outputs and no more.
    """
    return {"measurement": measurement, "output": output}


# ── Derived helpers ────────────────────────────────────────────


def is_standard(recipe):
    return recipe["support_level"] == STANDARD


def provided_measurements(recipe):
    return [entry["measurement"] for entry in recipe["provides"]]


def requires_resource(recipe, kind):
    return any(entry["kind"] == kind for entry in recipe["resource_requirements"])


def resource_requirement(recipe, kind):
    """The first requirement of this kind, or None."""
    for entry in recipe["resource_requirements"]:
        if entry["kind"] == kind:
            return entry
    return None


def wired_terminals(recipe):
    """Terminals that attach to something on the node."""
    return [entry for entry in recipe["terminals"]
            if entry["binding"] not in UNWIRED_BINDINGS]


def required_external_parts(recipe):
    return [part for part in recipe["external_parts"] if part["required"]]


def standard_conflict(recipe_a, recipe_b):
    """The blocking constraint between two recipes in Standard Mode, or None.

    Checked in BOTH directions on purpose. Only pH declares the conductivity
    conflict; asking "does the EC recipe forbid pH?" must still find it, or
    the answer would depend on the order the planner happens to iterate in.
    """
    for owner, other in ((recipe_a, recipe_b), (recipe_b, recipe_a)):
        tags = set(other["compatibility_tags"])
        for entry in owner["compatibility_constraints"]:
            if entry["with_category"] in tags:
                # ``declared_by``/``applies_to`` describe the CONSTRAINT's
                # ownership, not the order it was asked about — a caller that
                # wants "the other recipe from where I stand" has to say which
                # side it is standing on.
                return {
                    "declared_by": owner["recipe_id"],
                    "applies_to": other["recipe_id"],
                    **entry,
                }
    return None


def physical_contract_complete(recipe):
    """Does this recipe say enough for a planner and a guide to act on it?

    Required of every STANDARD recipe. A PRO or unqualified slot is allowed to
    be incomplete — that incompleteness is exactly what its support level is
    announcing.
    """
    if not recipe["terminals"]:
        return False
    if not recipe["resource_requirements"]:
        return False
    if recipe["interface"] not in INTERFACES:
        return False
    # A recipe that needs power must say which rail, so the guide can name a
    # header pin instead of "the power pin".
    for entry in recipe["resource_requirements"]:
        if entry["kind"] == SUPPLY and entry["rail"] is None:
            return False
    # Every wired terminal must consume a resource the recipe actually
    # reserved. Without this a recipe could bind a terminal to an ADC it never
    # asked the planner for, and the plan would name a pin nothing allocated.
    declared = {entry["kind"] for entry in recipe["resource_requirements"]}
    for entry in recipe["terminals"]:
        needed = BINDING_RESOURCE.get(entry["binding"])
        if needed is not None and needed not in declared:
            return False
    return True


def validate(recipe):
    """Structural validation of one recipe. Returns a list of problems.

    Pure and planner-facing: it checks that a recipe is internally coherent,
    never that a particular board can host it. Board matching is the
    WiringPlanner's job and is deliberately not implemented in this pass.
    """
    problems = []
    rid = recipe.get("recipe_id", "<unnamed>")

    if recipe["support_level"] not in SUPPORT_LEVELS:
        problems.append(f"{rid}: unknown support level {recipe['support_level']!r}")
    if recipe["qualification"] not in QUALIFICATION_STATES:
        problems.append(f"{rid}: unknown qualification {recipe['qualification']!r}")
    if recipe["detection"] not in DETECTION_MODES:
        problems.append(f"{rid}: unknown detection mode {recipe['detection']!r}")
    if recipe["interface"] not in INTERFACES:
        problems.append(f"{rid}: unknown interface {recipe['interface']!r}")
    if recipe["supply_rail"] is not None and recipe["supply_rail"] not in SUPPLY_RAILS:
        problems.append(f"{rid}: unknown supply rail {recipe['supply_rail']!r}")
    if not isinstance(recipe["recipe_version"], int) or recipe["recipe_version"] < 1:
        problems.append(f"{rid}: recipe_version must be a positive integer")
    if not recipe["provides"]:
        problems.append(f"{rid}: provides nothing")

    for method in recipe["match_methods"]:
        if method not in MATCH_METHODS:
            problems.append(f"{rid}: unknown match method {method!r}")

    # Detection and match methods have to agree. Offering "auto detected" for
    # hardware that cannot be detected would put a button in the UI that can
    # never succeed.
    if recipe["detection"] == UNDETECTABLE and AUTO_DETECTED in recipe["match_methods"]:
        problems.append(f"{rid}: undetectable hardware cannot offer auto_detected")

    # Same failure, one step further out: "I own the reference product" is not
    # an answerable question when the class has no qualified reference, and
    # "mine looks like this" is not answerable without an identification hint.
    # Both would be buttons that can only ever end in a planner refusal.
    if EXACT_REFERENCE in recipe["match_methods"] and not recipe["reference_hardware"]:
        problems.append(
            f"{rid}: offers exact_reference with no reference hardware to match"
        )
    if VISUAL_MATCH in recipe["match_methods"] and recipe["identification"] is None:
        problems.append(
            f"{rid}: offers visual_match with no identification hints"
        )

    for entry in recipe["terminals"]:
        if entry["binding"] not in TERMINAL_BINDINGS:
            problems.append(
                f"{rid}: terminal {entry['label']} has unknown binding "
                f"{entry['binding']!r}"
            )
        # A terminal the user MUST connect cannot be bound to "leave it alone".
        if entry["required"] and entry["binding"] == BIND_NOT_CONNECTED:
            problems.append(
                f"{rid}: terminal {entry['label']} is required but bound to "
                f"not_connected"
            )

    declared = {entry["kind"] for entry in recipe["resource_requirements"]}
    for entry in recipe["terminals"]:
        needed = BINDING_RESOURCE.get(entry["binding"])
        if needed is not None and needed not in declared:
            problems.append(
                f"{rid}: terminal {entry['label']} binds to {needed} but the "
                f"recipe never requires that resource"
            )

    # External part endpoints must name terminals this module actually has.
    labels = {entry["label"] for entry in recipe["terminals"]}
    for part in recipe["external_parts"]:
        for endpoint in part["between"]:
            if endpoint["kind"] == PART_TERMINAL and endpoint["terminal"] not in labels:
                problems.append(
                    f"{rid}: external part {part['part_id']} attaches to "
                    f"terminal {endpoint['terminal']!r}, which does not exist"
                )

    for key in recipe["config_defaults"]["params"]:
        if key not in CONFIG_DEFAULT_PARAM_KEYS:
            problems.append(f"{rid}: config default {key!r} is not a device param")
    for key in PLANNER_OWNED_CONFIG_KEYS:
        if key in recipe["config_defaults"]:
            problems.append(
                f"{rid}: config_defaults may not carry {key!r} — that is the "
                f"planner's to decide"
            )

    # A frozen measurement range is a hardware-qualification claim. Making the
    # claim without the qualification is exactly the speculative encoding this
    # catalog exists to prevent.
    if recipe["measurement_range"] is not None:
        if recipe["range_qualification"] != QUALIFIED:
            problems.append(
                f"{rid}: measurement_range is frozen but range_qualification "
                f"is {recipe['range_qualification']!r}"
            )

    if is_standard(recipe) and not physical_contract_complete(recipe):
        problems.append(f"{rid}: STANDARD recipe has an incomplete physical contract")

    if is_standard(recipe) and recipe["qualification"] != QUALIFIED:
        problems.append(f"{rid}: STANDARD recipe is not qualified hardware")

    return problems

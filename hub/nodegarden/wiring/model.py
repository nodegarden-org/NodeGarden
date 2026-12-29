"""WiringPlan — one resolved, durable answer to "how does this node wire up?".

A WiringPlan is the single artifact two very different consumers read:

    the config pushed to the ESP32        (device_type + pin, nothing else)
    the wiring guide shown to a person    (which pad, which printed label,
                                           which resistor, which shared rail)

Keeping them on one artifact is the point. The alternative — a config path and
a guide path each deriving pins their own way — is two authorities that agree
right up until they do not, and the one that disagrees silently is the guide,
because nobody runs a test against a picture.


Why the plan is stored resolved, not recomputed
-----------------------------------------------
The plan carries exact GPIOs, printed labels, bus allocations and resolved
external-part placements — not just the recipe ids and board id it was derived
from. Recomputation would be cheaper and would be wrong: a planner change or a
recipe revision six months from now must not silently redraw a guide for wires
that are physically already in a box. What was planned is a historical fact.


Versioning
----------
``plan_schema_version``  the SHAPE of this document changed.
``planner_version``      the ALGORITHM's physical allocation semantics changed
                         in a way that could hand the same request a different
                         pin. Bump it for allocation order, candidate
                         filtering, preference handling or sharing rules.
                         Do NOT bump it for copy, typos, or new API surface —
                         a version that moves for cosmetic reasons stops
                         meaning anything, and this one has to survive being
                         read as "your wiring may differ from this plan".
"""

from __future__ import annotations

import hashlib
import json

PLAN_SCHEMA_VERSION = 1
PLANNER_VERSION = 1

# The only planning mode implemented. Pro/custom planning is a separate
# authority with different rules, and a plan says which one built it so a
# future reader never has to infer it from what the plan happens to contain.
STANDARD_MODE = "standard"


# ── Resolved terminal targets ──────────────────────────────────
#
# What a sensor pad is actually connected to, physically. A target is
# self-describing on purpose: the future guide must be able to draw a wire
# from this record alone, without reading the recipe, the board profile or the
# config JSON back in.
#
# Power and ground are BOTH ``shared_net`` rather than having a rail kind and a
# ground kind. They behave identically — many terminals, one board rail, a
# branch when the header runs out — and giving them two shapes would mean every
# consumer handling the same topology twice.

TARGET_GPIO = "gpio"
TARGET_SHARED_BUS_LINE = "shared_bus_line"
TARGET_SHARED_NET = "shared_net"
TARGET_NOT_CONNECTED = "not_connected"
TARGET_MODULE_LOCAL = "module_local"

TARGET_KINDS = (TARGET_GPIO, TARGET_SHARED_BUS_LINE, TARGET_SHARED_NET,
                TARGET_NOT_CONNECTED, TARGET_MODULE_LOCAL)


def gpio_target(gpio, board_label, role):
    """An exclusive GPIO.

    ``board_label`` is the silkscreen, and it is not decoration: on the 38-pin
    DevKit the pad printed "D2" is GPIO9, while GPIO2 is printed "IO2". A guide
    that told someone to find "pin 2" would be pointing at the SPI flash.
    """
    return {
        "kind": TARGET_GPIO,
        "gpio": gpio,
        "board_label": board_label,
        "role": role,
    }


def shared_bus_line_target(bus_id, line, gpio, board_label):
    """One line of a shared bus — the SDA or SCL every I2C module lands on."""
    return {
        "kind": TARGET_SHARED_BUS_LINE,
        "bus_id": bus_id,
        "line": line,
        "gpio": gpio,
        "board_label": board_label,
    }


def shared_net_target(net_id, net_kind, board_rail, board_labels):
    """A shared electrical net — the 3V3 rail or ground."""
    return {
        "kind": TARGET_SHARED_NET,
        "net_id": net_id,
        "net_kind": net_kind,
        "board_rail": board_rail,
        "board_labels": list(board_labels),
    }


def not_connected_target(reason):
    """A visible pad Standard Mode deliberately leaves alone.

    Represented rather than omitted because the user can SEE it. An instruction
    that silently skips a pin on the module in their hand reads as an
    instruction that forgot one.
    """
    return {"kind": TARGET_NOT_CONNECTED, "reason": reason}


def module_local_target(reason):
    """A pad that connects to something on the module, not to the node."""
    return {"kind": TARGET_MODULE_LOCAL, "reason": reason}


# ── Shared nets ────────────────────────────────────────────────

NET_POWER = "power"
NET_GROUND = "ground"


def shared_net(net_id, kind, board_rail, board_labels, board_pin_count, members):
    """A shared electrical net, with its topology stated honestly.

    Four sensors on a header with one 3V3 pin is not four connections to that
    pin — it is a branch, and the plan says so. Drawing it as four wires into
    one hole would be a diagram nobody can build.

    ``distribution_required`` is a fact, not a product recommendation. Whether
    the branch becomes a breadboard rail, a terminal block or a splitter is the
    WiringGuide's decision, and it is not made here.
    """
    ordered = sorted(members, key=lambda m: (m["device_id"], m["terminal"]))
    return {
        "net_id": net_id,
        "kind": kind,
        "board_rail": board_rail,
        "board_labels": list(board_labels),
        "board_pin_count": board_pin_count,
        "members": ordered,
        "fanout": len(ordered),
        "distribution_required": len(ordered) > board_pin_count,
    }


def net_member(instance_key, device_id, terminal):
    return {
        "instance_key": instance_key,
        "device_id": device_id,
        "terminal": terminal,
    }


# ── Shared buses ───────────────────────────────────────────────

BUS_I2C = "i2c"

# How a device's I2C address is established. NodeGarden has exactly one mode
# today and the plan states it rather than leaving a reader to assume:
#
#   runtime_probed  the driver probes its candidate addresses in a fixed order
#                   and verifies the chip ID. There is no address field in the
#                   device config contract, so the plan does not invent one.
ADDRESS_RUNTIME_PROBED = "runtime_probed"


def shared_bus(bus_id, kind, lines, members):
    ordered = sorted(members, key=lambda m: m["device_id"])
    return {
        "bus_id": bus_id,
        "kind": kind,
        "lines": lines,
        "members": ordered,
    }


def bus_line(gpio, board_label):
    return {"gpio": gpio, "board_label": board_label}


def bus_member(instance_key, device_id, standard_address, candidate_addresses):
    return {
        "instance_key": instance_key,
        "device_id": device_id,
        # The address the module answers at with its address-select terminal
        # left alone, which is what Standard Mode always does. NOT a chosen
        # address: nothing here straps a module to its alternate.
        "standard_address": standard_address,
        "candidate_addresses": list(candidate_addresses),
        "address_mode": ADDRESS_RUNTIME_PROBED,
    }


# ── Resolved external parts ────────────────────────────────────


def resolved_external_part(part_id, description, required, placement_note,
                           endpoints):
    """An external part with both of its endpoints already resolved.

    The DS18B20 pull-up is why this is resolved rather than referenced: the
    guide has to draw a resistor from a specific GPIO to a specific rail, and
    "see the recipe" is not a thing a diagram can do.
    """
    return {
        "part_id": part_id,
        "description": description,
        "required": required,
        "placement_note": placement_note,
        "endpoints": list(endpoints),
    }


def part_endpoint_terminal(instance_key, device_id, terminal, target):
    return {
        "kind": "sensor_terminal",
        "instance_key": instance_key,
        "device_id": device_id,
        "terminal": terminal,
        "target": target,
    }


def part_endpoint_net(net_id, net_kind, board_rail, board_labels):
    return {
        "kind": "shared_net",
        "net_id": net_id,
        "net_kind": net_kind,
        "board_rail": board_rail,
        "board_labels": list(board_labels),
    }


# ── Planner facts ──────────────────────────────────────────────
#
# Structured observations worth surfacing that are not refusals: a shared bus
# was formed, a rail needs a branch. Deliberately not a warnings: string[] —
# the same reason the recipe catalog refuses one. A UI can act on a code and
# cannot act on a sentence.

FACT_I2C_BUS_SHARED = "i2c_bus_shared"
FACT_POWER_DISTRIBUTION_REQUIRED = "power_distribution_required"
FACT_DEVICE_ID_PRESERVED = "device_id_preserved"
FACT_MULTI_OUTPUT_DEVICE = "multi_output_device"

PLANNER_FACT_CODES = (FACT_I2C_BUS_SHARED, FACT_POWER_DISTRIBUTION_REQUIRED,
                      FACT_DEVICE_ID_PRESERVED, FACT_MULTI_OUTPUT_DEVICE)


def planner_fact(code, **context):
    if code not in PLANNER_FACT_CODES:
        raise ValueError(f"unknown planner fact: {code}")
    return {"code": code, "context": dict(context)}


# ── Serialization ──────────────────────────────────────────────


def serialize_canonical(plan) -> str:
    """Byte-stable JSON for the same plan.

    The no-op replanning guarantee is stated in bytes, so it needs a canonical
    form. Nothing in a plan is time-stamped, so equality here really is "the
    same physical allocation" and not "computed in the same second".
    """
    return json.dumps(plan, sort_keys=True, separators=(",", ":"))


# ── Plan identity ──────────────────────────────────────────────
#
# The user reviews a plan on one screen and applies it on another, and the hub
# recomputes in between. Recomputation reads facts that can move underneath a
# preview — the node's discovery report, its board identity, the plan already
# installed — so "the same request" does not by itself mean "the same wiring".
#
# The fingerprint is the smallest thing that closes that gap: an identity for
# the PHYSICAL content of a plan, computed by the hub, carried by the client,
# and handed back on apply. The client never computes it and never inspects
# it, which is the point — deciding which parts of a plan are electrical is
# hardware knowledge, and hardware knowledge lives here.

# What "the same wiring" means, field by field. Everything that decides where a
# wire goes is in; nothing else is. Intervals are excluded because changing how
# often a sensor is read moves no wire — the interval step legitimately runs
# AFTER the wiring guide, and a fingerprint that changed there would send the
# user back to re-review a diagram that had not moved. `planner_facts` is
# excluded as derived: every fact restates something in the buses and nets that
# are already covered.
_ELECTRICAL_FIELDS = (
    "plan_schema_version",
    "planner_version",
    "planner_mode",
    "board",
    "devices",
    "shared_buses",
    "shared_nets",
    "config_devices",
)


def electrical_projection(plan) -> dict:
    """The part of a plan that decides where a wire physically goes."""
    return {field: plan[field] for field in _ELECTRICAL_FIELDS if field in plan}


def plan_fingerprint(plan) -> str:
    """Stable identity for a plan's physical content.

    Deliberately a plain digest of the canonical electrical projection, not a
    signed or secret value: it defends against a plan changing underfoot, not
    against a client that wants to lie about which plan it saw. A client that
    forges one gets the wiring it asked for, which it could have asked for
    directly.
    """
    return hashlib.sha256(
        serialize_canonical(electrical_projection(plan)).encode("utf-8")
    ).hexdigest()


# ── Validation ─────────────────────────────────────────────────
#
# Structural self-checks over a finished plan. This is ADDITIVE to the real
# config validator, which stays authoritative for config shape — see
# planner.py, which runs both. What is checked here is what only the plan can
# know: that its physical claims are internally consistent, and that no recipe
# provenance leaked into the part of the document the ESP32 receives.

# Fields that must never reach the node. Each has an obvious-looking
# justification at the moment someone adds it, which is why they are named.
FORBIDDEN_CONFIG_KEYS = ("recipe_id", "recipe_version", "match_method",
                         "match_provenance", "match_evidence",
                         "visual_profile", "instance_key", "support_level",
                         "qualification")


def validate_plan(plan, pin_map=None) -> list[str]:
    """Structural validation of a finished plan. Returns a list of problems."""
    problems = []

    if plan["plan_schema_version"] != PLAN_SCHEMA_VERSION:
        problems.append(
            f"unknown plan_schema_version {plan['plan_schema_version']!r}"
        )

    device_ids = [entry["device_id"] for entry in plan["devices"]]
    if len(device_ids) != len(set(device_ids)):
        problems.append("duplicate device_id inside one plan")

    instance_keys = [entry["instance_key"] for entry in plan["devices"]]
    if len(instance_keys) != len(set(instance_keys)):
        problems.append("duplicate instance_key inside one plan")

    known_ids = set(device_ids)
    exclusive_gpios: dict[int, str] = {}
    bus_gpios = {
        line["gpio"]
        for bus in plan["shared_buses"]
        for line in bus["lines"].values()
    }

    for device in plan["devices"]:
        for entry in device["resolved_terminals"]:
            target = entry["target"]
            if target["kind"] not in TARGET_KINDS:
                problems.append(
                    f"{device['device_id']}.{entry['terminal']}: unknown "
                    f"target kind {target['kind']!r}"
                )
                continue
            if entry["required"] and target["kind"] == TARGET_NOT_CONNECTED:
                problems.append(
                    f"{device['device_id']}.{entry['terminal']} is required "
                    f"but resolved to not_connected"
                )
            if target["kind"] != TARGET_GPIO:
                continue

            gpio = target["gpio"]
            if gpio in exclusive_gpios:
                problems.append(
                    f"GPIO {gpio} allocated to both "
                    f"{exclusive_gpios[gpio]} and {device['device_id']}"
                )
            exclusive_gpios[gpio] = device["device_id"]
            if gpio in bus_gpios:
                problems.append(
                    f"GPIO {gpio} is both a shared bus line and an exclusive "
                    f"allocation for {device['device_id']}"
                )
            if pin_map is not None:
                pin = pin_map.get(str(gpio))
                if pin is None:
                    problems.append(
                        f"{device['device_id']}: GPIO {gpio} is not exposed on "
                        f"this board"
                    )
                elif pin["label"] != target["board_label"]:
                    problems.append(
                        f"{device['device_id']}: GPIO {gpio} is printed "
                        f"{pin['label']!r}, plan says {target['board_label']!r}"
                    )

    for net in plan["shared_nets"]:
        if net["fanout"] != len(net["members"]):
            problems.append(f"net {net['net_id']}: fanout disagrees with members")
        if net["distribution_required"] != (
            net["fanout"] > net["board_pin_count"]
        ):
            problems.append(
                f"net {net['net_id']}: distribution_required disagrees with "
                f"fanout vs board pin count"
            )
        for member in net["members"]:
            if member["device_id"] not in known_ids:
                problems.append(
                    f"net {net['net_id']}: member {member['device_id']} is not "
                    f"a device in this plan"
                )

    for bus in plan["shared_buses"]:
        addresses: dict[str, str] = {}
        for member in bus["members"]:
            if member["device_id"] not in known_ids:
                problems.append(
                    f"bus {bus['bus_id']}: member {member['device_id']} is not "
                    f"a device in this plan"
                )
            address = member["standard_address"]
            if address in addresses:
                problems.append(
                    f"bus {bus['bus_id']}: {addresses[address]} and "
                    f"{member['device_id']} both answer at {address}"
                )
            addresses[address] = member["device_id"]

    if set(plan["config_devices"]) != known_ids:
        problems.append("config_devices does not cover exactly the plan devices")
    if set(plan["config_intervals"]) != known_ids:
        problems.append("config_intervals does not cover exactly the plan devices")

    for device_id, entry in plan["config_devices"].items():
        for key in FORBIDDEN_CONFIG_KEYS:
            if key in entry:
                problems.append(
                    f"config device {device_id} carries {key!r} — recipe "
                    f"provenance must never reach the node"
                )

    return problems

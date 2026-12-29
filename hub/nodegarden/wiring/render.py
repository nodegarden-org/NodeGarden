"""Render the WiringPlanner reference tables that appear in living docs.

Same discipline as the board and recipe tables: a hand-written table in a doc
is an independent authority, and independent authorities drift. The prose keeps
its say over intent; it loses its say over which refusal codes exist, which
resource pools a board offers a planner, and what a device_id is called.

Regenerate with:  python scripts/render_wiring_planner_tables.py
"""

from __future__ import annotations

from ..boards.catalog import BOARD_PROFILES, as_map
from ..boards.model import is_standard_available
from ..recipes.catalog import SENSOR_RECIPES
from ..recipes.model import BINDING_RESOURCE, TERMINAL_BINDINGS, UNWIRED_BINDINGS
from . import errors as err
from .device_ids import DEVICE_ID_BASENAMES
from .model import PLANNER_VERSION, PLAN_SCHEMA_VERSION, TARGET_KINDS
from .planner import EXCLUSIVE_POOLS, _candidates

BEGIN = "<!-- BEGIN GENERATED wiring-planner (scripts/render_wiring_planner_tables.py) -->"
END = "<!-- END GENERATED wiring-planner -->"

# Every refusal code, with what the person in front of the hardware would have
# to change. Written here rather than in prose so a new code cannot be added
# without deciding what it means for the user.
ERROR_GUIDANCE = {
    err.BOARD_IDENTITY_REQUIRED:
        "Establish the board — reflash with an identity, or select it by hand.",
    err.BOARD_NOT_STANDARD_PLANNABLE:
        "Use a different board. Standard Mode does not plan this one.",
    err.UNKNOWN_RECIPE: "Choose hardware from the catalog.",
    err.RECIPE_VERSION_MISMATCH:
        "Re-select the hardware; the catalog entry has moved on.",
    err.RECIPE_NOT_STANDARD_SUPPORTED:
        "Choose a Standard alternative, or wait for Pro planning.",
    err.DETECTED_ONLY_NOT_DETECTED:
        "Connect the device and let discovery find it, or choose a Standard one.",
    err.INVALID_RECIPE_CONTRACT: "Report it — the catalog entry is incomplete.",
    err.INVALID_MATCH_PROVENANCE:
        "Re-answer the hardware question; the evidence does not fit this recipe.",
    err.CUSTOM_HARDWARE_REQUIRES_PRO:
        "Pick a supported recipe, or use Pro/custom planning.",
    err.RECIPE_COMPATIBILITY_CONFLICT:
        "Split the two sensors across nodes, or drop one.",
    err.I2C_ADDRESS_CONFLICT:
        "Drop one of the two modules; Standard Mode does not strap addresses.",
    err.RESOURCE_UNAVAILABLE: "This board has no pin that can do it.",
    err.RESOURCE_EXHAUSTED: "Remove a sensor, or add a second node.",
    err.DUPLICATE_INSTANCE_KEY: "Client bug — two devices share one key.",
    err.INVALID_OPERATIONAL_SETTING: "Correct the setting; it is not a hardware fault.",
    err.EMPTY_PLAN_REQUEST: "Select at least one device.",
    err.CONFIG_PROJECTION_INVALID:
        "Report it — the planner produced a config the hub rejects.",
}


def _versions():
    return [
        f"- Plan schema version: **{PLAN_SCHEMA_VERSION}** — the SHAPE of the "
        f"stored document.",
        f"- Planner version: **{PLANNER_VERSION}** — the ALGORITHM's physical "
        f"allocation semantics. A bump means the same request could now be "
        f"given a different pin.",
        "",
    ]


def _error_table():
    lines = ["| Code | What the user can do |", "|---|---|"]
    for code in err.PLANNER_ERROR_CODES:
        lines.append(f"| `{code}` | {ERROR_GUIDANCE[code]} |")
    lines.append("")
    return lines


def _target_table():
    lines = ["| Target kind | Means |", "|---|---|"]
    described = {
        "gpio": "An exclusive pin, with its logical number, printed label and role.",
        "shared_bus_line": "One line of a shared bus — the SDA or SCL every I2C module lands on.",
        "shared_net": "A shared electrical net: the supply rail or ground.",
        "not_connected": "A visible pad Standard Mode deliberately leaves alone.",
        "module_local": "A pad wired to something on the module, never to the node.",
    }
    for kind in TARGET_KINDS:
        lines.append(f"| `{kind}` | {described[kind]} |")
    lines.append("")
    return lines


def _binding_table():
    lines = ["| Terminal binding | Reserves |", "|---|---|"]
    for binding in TERMINAL_BINDINGS:
        resource = BINDING_RESOURCE.get(binding)
        reserved = f"`{resource}`" if resource else "— nothing on the board —"
        lines.append(f"| `{binding}` | {reserved} |")
    lines.append("")
    return lines


def _device_id_table():
    lines = ["| Runtime device type | device_id stem |", "|---|---|"]
    for device_type in sorted(DEVICE_ID_BASENAMES):
        lines.append(f"| `{device_type}` | `{DEVICE_ID_BASENAMES[device_type]}_N` |")
    lines.append("")
    return lines


def _pool_table():
    """What each board can actually offer, resolved through the real filter."""
    lines = [
        "| Board | Standard planning | ADC inputs | OneWire | Digital (pull-up) |",
        "|---|---|---|---|---|",
    ]
    for board in BOARD_PROFILES:
        pins = as_map(board["pins"])
        eligibility = board["standard_planning"]
        state = "yes" if eligibility["enabled"] else f"no — `{eligibility['reason']}`"

        cells = []
        for kind in ("adc_input", "onewire_bus", "digital_input"):
            requirement = {
                "kind": kind, "sharing": "exclusive", "rail": None,
                "params": ({"requires_internal_pull_up": True}
                           if kind == "digital_input" else {}),
                "note": None,
            }
            candidates = _candidates(board, pins, {}, kind, requirement)
            labelled = ", ".join(
                f"{pins[str(gpio)]['label']} ({gpio})" for gpio in candidates
            ) or "— none —"
            cells.append(labelled)

        lines.append(
            f"| {board['display_name']} | {state} | " + " | ".join(cells) + " |"
        )
    lines.append("")
    lines.append(
        "Order is the planner's own preference order: the board's "
        "`preferred_resources` first, then every other safe pin in ascending "
        "GPIO order. Restricted pins never appear."
    )
    lines.append("")
    return lines


def _standard_hardware_table():
    lines = [
        "| Recipe | Device type | Reserves | Unwired terminals | External parts |",
        "|---|---|---|---|---|",
    ]
    for recipe in SENSOR_RECIPES:
        if recipe["support_level"] not in ("standard", "detected_only"):
            continue
        reserves = ", ".join(
            f"`{entry['kind']}`" for entry in recipe["resource_requirements"]
        ) or "— none —"
        unwired = ", ".join(
            f"{entry['label']} (`{entry['binding_reason']}`)"
            for entry in recipe["terminals"]
            if entry["binding"] in UNWIRED_BINDINGS
        ) or "—"
        parts = ", ".join(
            part["description"] for part in recipe["external_parts"]
        ) or "—"
        lines.append(
            f"| `{recipe['recipe_id']}` | `{recipe['device_type']}` | "
            f"{reserves} | {unwired} | {parts} |"
        )
    lines.append("")
    return lines


def render() -> str:
    """The generated documentation block, marker to marker."""
    lines = [
        BEGIN,
        "",
        "<!-- Generated from hub/nodegarden/wiring/. Do not edit by hand:",
        "     hub/tests/test_wiring_planner_docs_generated.py fails when this",
        "     drifts. -->",
        "",
        "### Versions",
        "",
    ]
    lines += _versions()
    lines += ["### Board resource pools", ""]
    lines += _pool_table()
    lines += ["### Plannable hardware", ""]
    lines += _standard_hardware_table()
    lines += ["### Terminal bindings", ""]
    lines += _binding_table()
    lines += ["### Resolved terminal targets", ""]
    lines += _target_table()
    lines += ["### Device id allocation", ""]
    lines += _device_id_table()
    lines += ["### Planner refusals", ""]
    lines += _error_table()
    lines.append(END)
    return "\n".join(lines)


def replace_block(text: str) -> str:
    """Swap the generated block inside a markdown document."""
    start = text.index(BEGIN)
    end = text.index(END) + len(END)
    return text[:start] + render() + text[end:]


# Names read only by the renderer's own table, kept explicit so a reader of
# EXCLUSIVE_POOLS can see it has a second consumer.
__all__ = ["BEGIN", "END", "ERROR_GUIDANCE", "EXCLUSIVE_POOLS", "render",
           "replace_block", "is_standard_available"]

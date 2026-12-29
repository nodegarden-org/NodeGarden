"""Render the sensor recipe reference tables that appear in living documentation.

Same discipline as the board tables: a hand-written hardware table in a doc is
an independent authority, and independent authorities drift. The prose keeps
its say over intent; it loses its say over which terminal is called what and
which supply rail a module needs.

Regenerate with:  python scripts/render_sensor_recipe_tables.py
"""

from __future__ import annotations

from .catalog import SENSOR_RECIPES, recipes_for_measurement
from .measurements import MEASUREMENTS
from .model import PENDING_REFERENCE_QUALIFICATION

BEGIN = "<!-- BEGIN GENERATED sensor-recipes (scripts/render_sensor_recipe_tables.py) -->"
END = "<!-- END GENERATED sensor-recipes -->"


def _terminals(recipe):
    if not recipe["terminals"]:
        return "— not specified —"
    parts = []
    for entry in recipe["terminals"]:
        label = entry["label"]
        if entry["alt_labels"]:
            label += " / " + " / ".join(entry["alt_labels"])
        parts.append(label if entry["required"] else f"({label})")
    return ", ".join(parts)


def _measurement_table():
    lines = [
        "| Measurement | Tier | Recipes (support level) |",
        "|---|---|---|",
    ]
    for entry in MEASUREMENTS:
        options = recipes_for_measurement(entry["measurement"])
        rendered = "<br>".join(
            f"`{r['recipe_id']}` — {r['support_level']}" for r in options
        ) or "— none —"
        lines.append(
            f"| {entry['label']} (`{entry['measurement']}`) "
            f"| {entry['tier']} | {rendered} |"
        )
    lines.append("")
    return lines


def _recipe_section(recipe):
    supply = recipe["supply_rail"] or "none (passive)"
    lines = [
        f"**{recipe['display_name']}** — `{recipe['recipe_id']}` v{recipe['recipe_version']}",
        "",
        f"- Compatibility class: {recipe['compatibility_class_name']}",
        f"- Support level: `{recipe['support_level']}` · "
        f"qualification: `{recipe['qualification']}`",
        f"- Runtime device type: `{recipe['device_type']}`",
        "- Provides: "
        + ", ".join(
            p["measurement"] + (f" (`{p['output']}`)" if p["output"] else "")
            for p in recipe["provides"]
        ),
        f"- Interface: `{recipe['interface']}` · supply: {supply}",
        f"- Terminals: {_terminals(recipe)}",
        f"- Interpretation: `{recipe['interpretation']['kind']}`",
        f"- Detection: `{recipe['detection']}` · "
        f"reported by discovery today: {'yes' if recipe['detection_reported'] else 'no'}",
    ]

    if recipe["i2c_addresses"]:
        lines.append("- I2C addresses: "
                     + ", ".join(f"`{a}`" for a in recipe["i2c_addresses"]))

    if recipe["external_parts"]:
        lines.append("- Required external parts:")
        for part in recipe["external_parts"]:
            marker = "" if part["required"] else " (optional)"
            lines.append(f"  - **{part['description']}**{marker} — {part['placement']}")

    if recipe["reference_hardware"]:
        lines.append("- Reference hardware (evidence, not identity):")
        for ref in recipe["reference_hardware"]:
            lines.append(f"  - {ref['manufacturer']} {ref['model']} — `{ref['role']}`")
    else:
        lines.append("- Reference hardware: — none qualified —")

    if recipe["range_qualification"] == PENDING_REFERENCE_QUALIFICATION:
        lines.append("- Measurement range: **not qualified** — no range is "
                     "frozen for this class yet")

    if recipe["usage_constraints"]:
        lines.append("- Usage constraints:")
        for entry in recipe["usage_constraints"]:
            lines.append(f"  - `{entry['code']}` — {entry['note']}")

    if recipe["compatibility_tags"]:
        lines.append("- Compatibility tags: "
                     + ", ".join(f"`{t}`" for t in recipe["compatibility_tags"]))

    if recipe["compatibility_constraints"]:
        lines.append("- Compatibility constraints:")
        for entry in recipe["compatibility_constraints"]:
            lines.append(
                f"  - `{entry['standard_policy']}` with `{entry['with_category']}` "
                f"— `{entry['reason_code']}`"
            )

    lines.append("- Match methods: "
                 + ", ".join(f"`{m}`" for m in recipe["match_methods"]))

    if recipe["notes"]:
        lines.append(f"- Note: {recipe['notes']}")

    lines.append("")
    return lines


def render() -> str:
    """The generated documentation block, marker to marker."""
    lines = [
        BEGIN,
        "",
        "<!-- Generated from hub/nodegarden/recipes/catalog.py. Do not edit by",
        "     hand: hub/tests/test_sensor_recipe_docs_generated.py fails when",
        "     this drifts. -->",
        "",
        "A recipe is a hardware COMPATIBILITY CLASS, not a manufacturer SKU.",
        "Reference hardware below is the evidence NodeGarden qualified against;",
        "clones and unbranded boards matching the same terminals, connector and",
        "supply belong to the same recipe.",
        "",
        "### Measurement → recipe",
        "",
    ]
    lines += _measurement_table()
    lines += ["### Recipes", ""]
    for recipe in SENSOR_RECIPES:
        lines += _recipe_section(recipe)
        lines.append("---")
        lines.append("")
    lines.append(END)
    return "\n".join(lines)


def replace_block(text: str) -> str:
    """Swap the generated block inside a markdown document."""
    start = text.index(BEGIN)
    end = text.index(END) + len(END)
    return text[:start] + render() + text[end:]

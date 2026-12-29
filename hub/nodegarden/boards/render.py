"""Render the board reference tables that appear in living documentation.

Documentation used to restate pin truth by hand, which made it an independent
authority that drifted: the architecture doc had the ESP32-CAM's I2C bus on
GPIO26/27 (pins that board does not even break out) while the seed and the
firmware both used 14/15, and it listed GPIO36/39 as "extra pin vs 30-pin"
when both are on the 30-pin header.

So the tables are generated from the catalog and checked in, with a test that
fails when the checked-in text no longer matches. Prose keeps its authority
over intent; it loses its authority over pin numbers.

Regenerate with:  python scripts/render_board_tables.py
"""

from __future__ import annotations

from .catalog import BOARD_PROFILES, as_map
from .model import active_restrictions, is_standard_available

BEGIN = "<!-- BEGIN GENERATED board-reference (scripts/render_board_tables.py) -->"
END = "<!-- END GENERATED board-reference -->"


def _label(pins, gpio):
    entry = pins.get(str(gpio))
    return f"{entry['label']} (GPIO{gpio})" if entry else f"GPIO{gpio}"


def _preferred(pins, order):
    return ", ".join(_label(pins, gpio) for gpio in order) or "— none —"


def _board_section(profile):
    pins = as_map(profile["pins"])
    lines = [
        f"**{profile['display_name']}** — `{profile['board_profile_id']}`",
        "",
        f"Reference layout: {profile['reference_layout']}",
        "",
        f"- Exposed GPIOs: {len(pins)}",
        f"- I2C bus: SDA {_label(pins, profile['i2c_sda_pin'])}, "
        f"SCL {_label(pins, profile['i2c_scl_pin'])}",
        "- Power rails: "
        + ", ".join(
            f"{'/'.join(rail['labels'])} ({rail['nominal_v']:g} V"
            + (f", ×{rail['pin_count']}" if rail["pin_count"] > 1 else "")
            + ")"
            for rail in profile["power_rails"]
        ),
        "",
        "Preferred resources, in the order Standard Mode should spend them:",
        "",
        f"- analog: {_preferred(pins, profile['preferred_resources']['analog'])}",
        f"- 1-Wire: {_preferred(pins, profile['preferred_resources']['onewire'])}",
        f"- digital: {_preferred(pins, profile['preferred_resources']['digital'])}",
        "",
    ]

    restricted = [
        (gpio, entry)
        for gpio, entry in sorted(pins.items(), key=lambda kv: int(kv[0]))
        if not is_standard_available(entry)
    ]
    if restricted:
        lines += [
            "Exposed but not offered by Standard Mode:",
            "",
            "| Pin | GPIO | Severity | Why |",
            "|---|---|---|---|",
        ]
        for gpio, entry in restricted:
            worst = active_restrictions(entry)[0]
            lines.append(
                f"| {entry['label']} | {gpio} | `{worst['severity']}` "
                f"| {worst['reason']} |"
            )
        lines.append("")

    return lines


def render() -> str:
    """The generated documentation block, marker to marker."""
    lines = [
        BEGIN,
        "",
        "<!-- Generated from hub/nodegarden/boards/catalog.py. Do not edit by",
        "     hand: hub/tests/test_board_profile_truth.py and",
        "     test_board_docs_generated.py fail when this drifts. -->",
        "",
        "Board identity is a flash-time declaration (see Board identity above).",
        "These tables describe what each canonical board physically exposes;",
        "which pins a given sensor gets is a planning decision made from the",
        "preferred resources below, not a fact restated here.",
        "",
    ]
    for profile in BOARD_PROFILES:
        lines += _board_section(profile)
        lines.append("---")
        lines.append("")
    lines.append(END)
    return "\n".join(lines)


def replace_block(text: str) -> str:
    """Swap the generated block inside a markdown document."""
    start = text.index(BEGIN)
    end = text.index(END) + len(END)
    return text[:start] + render() + text[end:]

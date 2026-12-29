"""Documentation must not become a second planner authority.

Same discipline the board and recipe tables established. The specific failure
this prevents: a doc listing the pins a board "offers the planner" is a pin
table, and a pin table nobody generates is a pin table that goes stale — which
is how the repository came to hold four disagreeing ones.
"""

from pathlib import Path

import pytest

from nodegarden.wiring.render import BEGIN, END, render

REPO_ROOT = Path(__file__).resolve().parents[2]
PLANNER_DOC = REPO_ROOT / "docs" / "WIRING_PLANNER.md"


@pytest.mark.skipif(not PLANNER_DOC.exists(), reason="docs not present")
def test_planner_tables_are_the_generated_ones():
    text = PLANNER_DOC.read_text(encoding="utf-8")

    assert BEGIN in text and END in text, (
        "the generated wiring-planner markers are gone from "
        "WIRING_PLANNER.md — hand-written pin tables are how documentation "
        "drifted away from the hardware in the first place"
    )

    checked_in = text[text.index(BEGIN):text.index(END) + len(END)]
    assert checked_in == render(), (
        "wiring planner tables in WIRING_PLANNER.md are stale.\n"
        "Run: python scripts/render_wiring_planner_tables.py"
    )


@pytest.mark.skipif(not PLANNER_DOC.exists(), reason="docs not present")
def test_the_generated_block_carries_the_load_bearing_planner_facts():
    """A renderer that silently stopped emitting a section would leave the
    drift test passing against an empty block."""
    text = PLANNER_DOC.read_text(encoding="utf-8")
    block = text[text.index(BEGIN):text.index(END)]

    # The board that cannot be planned, stated as unplannable with its reason.
    assert "board_resources_reserved" in block
    # Every refusal code reached the page — the frontend writes copy from these.
    from nodegarden.wiring import errors

    for code in errors.PLANNER_ERROR_CODES:
        assert code in block, code
    # The device-id convention, so nobody invents a second one.
    assert "water_temp_N" in block
    # The required part with no other home in the product.
    assert "4.7 kΩ resistor" in block


@pytest.mark.skipif(not PLANNER_DOC.exists(), reason="docs not present")
def test_the_prose_does_not_restate_pins_by_hand():
    """Everything above the generated block is intent. A GPIO number in the
    prose would be a second pin authority with no test behind it."""
    import re

    text = PLANNER_DOC.read_text(encoding="utf-8")
    prose = text[:text.index(BEGIN)]
    # The one config example is a projection illustration and names its pins in
    # a fenced block; drop fenced blocks before looking for stray numbers.
    prose = re.sub(r"```.*?```", "", prose, flags=re.DOTALL)
    assert not re.search(r"\bGPIO\s?\d+\b", prose), (
        "the planner prose names a GPIO — pins belong in the generated table"
    )

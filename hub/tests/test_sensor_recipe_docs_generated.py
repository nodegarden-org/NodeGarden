"""Documentation must not become a second hardware authority.

Same discipline the board tables established: the recipe reference is
generated from the catalog, and this test is what makes that stick. Edit the
catalog without regenerating and it fails; edit the tables by hand and it
fails.

The failure this prevents is specific and has happened before with pins: a doc
saying a module takes 5V while the catalog says 3V3 is a doc that will destroy
someone's sensor, and prose has no test to catch it.
"""

from pathlib import Path

import pytest

from nodegarden.recipes.render import BEGIN, END, render

REPO_ROOT = Path(__file__).resolve().parents[2]
CONTRACT_DOC = REPO_ROOT / "docs" / "SENSOR_RECIPE_CONTRACT.md"


@pytest.mark.skipif(not CONTRACT_DOC.exists(), reason="docs not present")
def test_recipe_tables_are_the_generated_ones():
    text = CONTRACT_DOC.read_text(encoding="utf-8")

    assert BEGIN in text and END in text, (
        "the generated sensor-recipe markers are gone from "
        "SENSOR_RECIPE_CONTRACT.md — hand-written hardware tables are how "
        "documentation drifted away from the hardware in the first place"
    )

    checked_in = text[text.index(BEGIN):text.index(END) + len(END)]
    assert checked_in == render(), (
        "sensor recipe tables in SENSOR_RECIPE_CONTRACT.md are stale.\n"
        "Run: python scripts/render_sensor_recipe_tables.py"
    )


@pytest.mark.skipif(not CONTRACT_DOC.exists(), reason="docs not present")
def test_the_generated_block_carries_the_load_bearing_hardware_facts():
    """A renderer that silently stopped emitting a section would leave the
    drift test passing against an empty block."""
    text = CONTRACT_DOC.read_text(encoding="utf-8")
    block = text[text.index(BEGIN):text.index(END)]

    # The required part that has no other home in the product.
    assert "4.7 kΩ resistor" in block
    # The unqualified range, stated as unqualified.
    assert "not qualified" in block
    # The structured constraint, not a sentence about it.
    assert "conductivity_excitation" in block
    # Every recipe reached the page.
    from nodegarden.recipes.catalog import SENSOR_RECIPES
    for recipe in SENSOR_RECIPES:
        assert recipe["recipe_id"] in block, recipe["recipe_id"]

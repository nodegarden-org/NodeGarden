"""Documentation must not become a second pin authority again.

The board tables in the living docs are generated from the catalog. This test
is what makes that stick: edit the catalog without regenerating and it fails,
edit the tables by hand and it fails. Before, the architecture doc claimed the
ESP32-CAM's I2C bus was on GPIO26/27 — pins that board does not break out —
while the seed and the firmware agreed it was 14/15, and nothing noticed.
"""

from pathlib import Path

import pytest

from nodegarden.boards.render import BEGIN, END, render

REPO_ROOT = Path(__file__).resolve().parents[2]
ARCHITECTURE_DOC = REPO_ROOT / "docs" / "ARCHITECTURE_HAPPY_PATH.md"


@pytest.mark.skipif(not ARCHITECTURE_DOC.exists(), reason="docs not present")
def test_architecture_board_tables_are_the_generated_ones():
    text = ARCHITECTURE_DOC.read_text(encoding="utf-8")

    assert BEGIN in text and END in text, (
        "the generated board-reference markers are gone from "
        "ARCHITECTURE_HAPPY_PATH.md — hand-written pin tables are how the "
        "docs drifted away from the board in the first place"
    )

    checked_in = text[text.index(BEGIN):text.index(END) + len(END)]
    assert checked_in == render(), (
        "board tables in ARCHITECTURE_HAPPY_PATH.md are stale.\n"
        "Run: python scripts/render_board_tables.py"
    )


@pytest.mark.skipif(not ARCHITECTURE_DOC.exists(), reason="docs not present")
def test_no_hand_written_pinout_tables_remain():
    """The old ASCII tables restated pins and contradicted the seed."""
    text = ARCHITECTURE_DOC.read_text(encoding="utf-8")
    assert "Standard Generic ESP32 DevKit 30-pin Pinout" not in text
    assert "Standard ESP32-CAM (AI-Thinker) Pinout" not in text

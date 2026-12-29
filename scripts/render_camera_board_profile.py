#!/usr/bin/env python3
"""Regenerate the firmware's integrated-camera profile header.

Usage:  python scripts/render_camera_board_profile.py

The camera bus mapping is generated from hub/nodegarden/boards/catalog.py so
that it has exactly one authority. hub/tests/test_camera_board_authority.py
fails if the checked-in header no longer matches what this produces.
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "hub"))

from nodegarden.boards.camera_render import FIRMWARE_HEADER, render  # noqa: E402


def main() -> int:
    target = REPO_ROOT / FIRMWARE_HEADER
    generated = render()
    if target.exists() and target.read_text(encoding="utf-8") == generated:
        print(f"{FIRMWARE_HEADER} already up to date")
        return 0
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(generated, encoding="utf-8")
    print(f"updated {FIRMWARE_HEADER}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Regenerate the sensor recipe reference tables inside the living documentation.

Usage:  python scripts/render_sensor_recipe_tables.py

The tables are generated from hub/nodegarden/recipes/catalog.py so that
hardware truth has exactly one authority.
hub/tests/test_sensor_recipe_docs_generated.py fails if the checked-in
documentation no longer matches what this produces.
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "hub"))

from nodegarden.recipes.render import BEGIN, replace_block  # noqa: E402

TARGETS = [REPO_ROOT / "docs" / "SENSOR_RECIPE_CONTRACT.md"]


def main() -> int:
    changed = []
    for path in TARGETS:
        text = path.read_text(encoding="utf-8")
        if BEGIN not in text:
            print(f"!! {path}: generated-block markers not found", file=sys.stderr)
            return 1
        updated = replace_block(text)
        if updated != text:
            path.write_text(updated, encoding="utf-8")
            changed.append(path)

    for path in changed:
        print(f"updated {path.relative_to(REPO_ROOT)}")
    if not changed:
        print("sensor recipe tables already up to date")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

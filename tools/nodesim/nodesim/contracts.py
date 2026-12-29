"""Imports from the hub that are part of the shared node contract."""

from __future__ import annotations

import sys
from pathlib import Path


def _ensure_hub_importable() -> None:
    try:
        import nodegarden  # noqa: F401
        return
    except ImportError:
        pass

    # The tool deliberately lives outside the hub package. In a source checkout,
    # make only the hub package importable rather than copying contract logic.
    hub_root = Path(__file__).resolve().parents[3] / "hub"
    if hub_root.is_dir():
        sys.path.insert(0, str(hub_root))


_ensure_hub_importable()

from nodegarden.onboarding.config_validator import (  # noqa: E402,F401
    ANALOG_TYPES,
    derive_measurement_ids,
    normalize,
    validate,
)


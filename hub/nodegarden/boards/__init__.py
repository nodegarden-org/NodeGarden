"""Canonical board truth: what each supported board physically exposes."""

from .model import (  # noqa: F401
    CONDITIONAL,
    HARD,
    PRO_WARNING,
    STANDARD_EXCLUSION,
    active_restrictions,
    is_standard_available,
    is_trusted_identity,
    legacy_types,
    project_pin_map,
    restriction_severity,
    standard_blockers,
)

"""Structured planner refusals.

A refusal has to survive the trip to a screen the user is looking at while
holding the hardware. "Cannot plan" does not: it answers none of the three
questions the person in front of the board is actually asking.

    what happened          the code
    what caused it         the context — which device, which recipe, which pin
    what can be done       the kind of next action the code implies

So every refusal is a record, never a raised Python string. A stack trace
leaking into a product error is how "ValueError: 34" ends up printed under a
pH probe, and there is no recovering the meaning after that.

User-facing copy is not here. The frontend owns wording; the backend owes it
enough structure to write wording against without re-deriving the cause.
"""

from __future__ import annotations

# ── Refusal codes ──────────────────────────────────────────────
#
# Grouped by what the user would have to change to get past them.

# The board is not a thing this planner can act on.
BOARD_IDENTITY_REQUIRED = "board_identity_required"
BOARD_NOT_STANDARD_PLANNABLE = "board_not_standard_plannable"

# The request names hardware the catalog cannot honour.
UNKNOWN_RECIPE = "unknown_recipe"
RECIPE_VERSION_MISMATCH = "recipe_version_mismatch"
RECIPE_NOT_STANDARD_SUPPORTED = "recipe_not_standard_supported"
DETECTED_ONLY_NOT_DETECTED = "detected_only_not_detected"
INVALID_RECIPE_CONTRACT = "invalid_recipe_contract"

# The evidence tying the user's hardware to that recipe does not hold up.
INVALID_MATCH_PROVENANCE = "invalid_match_provenance"
CUSTOM_HARDWARE_REQUIRES_PRO = "custom_hardware_requires_pro"

# The requested devices cannot coexist.
RECIPE_COMPATIBILITY_CONFLICT = "recipe_compatibility_conflict"
I2C_ADDRESS_CONFLICT = "i2c_address_conflict"

# The board cannot host what was asked of it.
RESOURCE_UNAVAILABLE = "resource_unavailable"
RESOURCE_EXHAUSTED = "resource_exhausted"

# The request itself is malformed.
DUPLICATE_INSTANCE_KEY = "duplicate_instance_key"
INVALID_OPERATIONAL_SETTING = "invalid_operational_setting"
EMPTY_PLAN_REQUEST = "empty_plan_request"

# The planner produced something the real config validator rejects. This is a
# planner bug, not a user error, and it is a code rather than an assertion so
# that it fails visibly at the API boundary instead of half-writing a config.
CONFIG_PROJECTION_INVALID = "config_projection_invalid"

PLANNER_ERROR_CODES = (
    BOARD_IDENTITY_REQUIRED,
    BOARD_NOT_STANDARD_PLANNABLE,
    UNKNOWN_RECIPE,
    RECIPE_VERSION_MISMATCH,
    RECIPE_NOT_STANDARD_SUPPORTED,
    DETECTED_ONLY_NOT_DETECTED,
    INVALID_RECIPE_CONTRACT,
    INVALID_MATCH_PROVENANCE,
    CUSTOM_HARDWARE_REQUIRES_PRO,
    RECIPE_COMPATIBILITY_CONFLICT,
    I2C_ADDRESS_CONFLICT,
    RESOURCE_UNAVAILABLE,
    RESOURCE_EXHAUSTED,
    DUPLICATE_INSTANCE_KEY,
    INVALID_OPERATIONAL_SETTING,
    EMPTY_PLAN_REQUEST,
    CONFIG_PROJECTION_INVALID,
)


def planner_error(code, message, **context):
    """One refusal. ``context`` is the structured cause, never prose."""
    if code not in PLANNER_ERROR_CODES:
        raise ValueError(f"unknown planner error code: {code}")
    return {"code": code, "message": message, "context": dict(context)}


class PlannerRefusal(Exception):
    """The planner will not produce a plan, and says exactly why.

    Carries every refusal it found rather than the first, so a user fixing
    three problems is told about three problems. Ordering is the planner's
    own deterministic ordering — a caller may rely on it.
    """

    def __init__(self, errors):
        self.errors = list(errors)
        codes = ", ".join(sorted({entry["code"] for entry in self.errors}))
        super().__init__(f"wiring plan refused: {codes}")

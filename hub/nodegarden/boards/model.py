"""BoardProfile semantics — what a board physically exposes, and on what terms.

A BoardProfile answers exactly one question:

    "What physical/electrical resources does this board expose?"

It does not answer "what does a pH module need" — that is SensorRecipe's job,
and mixing the two is how pin truth ends up duplicated in five places.

Two facts about a pin are deliberately kept apart, because collapsing them is
what made the old pin_map lossy:

    PHYSICAL   — the pin exists on the header and the silicon can do X.
    AVAILABLE  — NodeGarden is willing to hand it to a user in a given mode.

The old model expressed "not available" by omission, so a pin that does not
exist and a pin we simply do not recommend were indistinguishable. Pro Mode
needs to offer the second with a warning and refuse the first outright, so
availability now comes from explicit restrictions carried on a physical pin.

Severity semantics
------------------
HARD                — structurally impossible. Never offered, in any mode.
                      Assigning it cannot work: the pin drives SPI flash, or
                      the direction the device needs does not exist.
STANDARD_EXCLUSION  — physically possible, deliberately not offered in
                      Standard Mode. Pro Mode may allow it with a warning.
PRO_WARNING         — same availability as a standard exclusion today; a
                      distinct severity because the eventual Pro UI should
                      phrase "we do not recommend this" differently from
                      "Standard Mode does not do this".
CONDITIONAL         — availability depends on a runtime fact about this
                      specific node (has_psram, has_microsd, has_camera).
                      Unresolved is treated as unavailable: the conservative
                      reading is the only safe one when a wrong answer means a
                      sensor silently fights the SD card for a pin.

Standard Mode therefore offers a pin only when it carries no active
restriction at all. Pro Mode (not built in this pass) blocks HARD and warns on
the rest — see ``standard_blockers`` / ``restriction_severity`` for the seam.
"""

from __future__ import annotations

# ── Restriction severities ─────────────────────────────────────

HARD = "hard"
STANDARD_EXCLUSION = "standard_exclusion"
PRO_WARNING = "pro_warning"
CONDITIONAL = "conditional"

SEVERITIES = (HARD, STANDARD_EXCLUSION, PRO_WARNING, CONDITIONAL)

# Severities that make a pin unavailable in Standard Mode. Conditional
# restrictions are added by ``active_restrictions`` only when their fact says
# the conflict is real (or when it is unknown).
STANDARD_BLOCKING = (HARD, STANDARD_EXCLUSION, PRO_WARNING, CONDITIONAL)

# Runtime facts a conditional restriction may key off. These are per-node
# discovery facts, never part of board identity — the board says "this pin is
# shared with the SD slot", the node says whether a card is actually fitted.
CONDITION_FACTS = ("has_psram", "has_microsd", "has_camera")


def restriction(code, severity, reason, condition=None):
    """Build one restriction record.

    condition: ``{"fact": <CONDITION_FACTS>, "equals": bool}`` — the
    restriction is active when the node's fact matches. Required for
    CONDITIONAL, meaningless otherwise.
    """
    if severity not in SEVERITIES:
        raise ValueError(f"unknown restriction severity: {severity}")
    if severity == CONDITIONAL and condition is None:
        raise ValueError(f"conditional restriction {code} needs a condition")
    if condition is not None:
        if condition.get("fact") not in CONDITION_FACTS:
            raise ValueError(f"unknown condition fact in {code}: {condition}")
        if not isinstance(condition.get("equals"), bool):
            raise ValueError(f"condition in {code} needs an 'equals' boolean")
    return {
        "code": code,
        "severity": severity,
        "reason": reason,
        "condition": condition,
    }


def active_restrictions(pin, runtime_facts=None):
    """Restrictions in force for this pin given what we know about the node.

    ``runtime_facts`` is the node's discovered hardware (has_psram etc.). An
    absent or unknown fact leaves a conditional restriction active, because
    "we could not tell whether the SD card is using this pin" must not read as
    "the pin is free".
    """
    facts = runtime_facts or {}
    active = []
    for entry in pin.get("restrictions") or []:
        condition = entry.get("condition")
        if condition is None:
            active.append(entry)
            continue
        known = facts.get(condition["fact"])
        if known is None or bool(known) == condition["equals"]:
            active.append(entry)
    return active


def standard_blockers(pin, runtime_facts=None):
    """Restrictions that keep this pin out of Standard Mode."""
    return [
        entry
        for entry in active_restrictions(pin, runtime_facts)
        if entry["severity"] in STANDARD_BLOCKING
    ]


def is_standard_available(pin, runtime_facts=None):
    return not standard_blockers(pin, runtime_facts)


def restriction_severity(pin, runtime_facts=None):
    """Worst active severity on this pin, or None. The Pro Mode seam.

    Pro Mode blocks HARD and warns on everything else; that decision needs
    exactly this value plus the reasons from ``active_restrictions``.
    """
    order = {HARD: 3, CONDITIONAL: 2, STANDARD_EXCLUSION: 1, PRO_WARNING: 0}
    active = active_restrictions(pin, runtime_facts)
    if not active:
        return None
    return max((entry["severity"] for entry in active), key=lambda s: order[s])


# ── Legacy projection ──────────────────────────────────────────
#
# ``types`` predates this model and is still read by the config validator and
# the custom pin editor. It is now DERIVED from the canonical facts rather
# than authored separately, so it cannot drift into a second truth. It answers
# only "what may Standard Mode offer here", which is what its consumers
# already assumed it meant.

def legacy_types(pin, runtime_facts=None):
    """Project a canonical pin onto the legacy ``types`` vocabulary."""
    if not is_standard_available(pin, runtime_facts):
        return []

    types = []
    # Only ADC1 is offerable as analog: ADC2 shares its hardware with the
    # Wi-Fi radio and cannot be read while the radio is up, which is always.
    analog = pin.get("analog_in") and pin.get("adc") == "adc1"
    digital = pin.get("digital_out")

    if analog and not digital:
        types.append("analog_input_only")
    else:
        if digital:
            types.append("digital")
        if analog:
            types.append("analog")
    return types


def project_pin_map(pin_map, runtime_facts=None):
    """Canonical pin map -> the wire shape the API and validator consume."""
    return {
        key: {**pin, "types": legacy_types(pin, runtime_facts)}
        for key, pin in pin_map.items()
    }


# ── Board identity trust ───────────────────────────────────────
#
# Migration 010 kept the board_profile_id of rows written by the old guessing
# path and marked their provenance 'unknown'. Those values look exactly like
# real ones, so anything that turns a board profile into automatic electrical
# decisions has to ask how the identity was established first.

TRUSTED_IDENTITY_SOURCES = ("reported", "manual")


def is_trusted_identity(board_identity_source):
    """May this node's board profile drive automatic Standard planning?

    'unknown' means the board was never established — a legacy row may still
    carry bp_devkit30 from the days when discovery guessed it. Displaying that
    is fine; wiring a probe to a pin because of it is not.
    """
    return board_identity_source in TRUSTED_IDENTITY_SOURCES

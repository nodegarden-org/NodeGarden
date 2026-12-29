"""Match provenance — why we believe THIS user's hardware is THIS recipe.

Two questions that look alike and are not:

  RECIPE QUALIFICATION      How well has NodeGarden established this hardware
                            class at all?  (catalog fact, model.py)
  INSTALLATION PROVENANCE   Why do we believe the thing plugged into this
                            node belongs to that class?  (per-install fact,
                            this module)

A perfectly qualified recipe can be attached to a node on the flimsiest of
evidence ("mine looks like that one"), and that is a legitimate, supported
outcome — most hobby hardware is unbranded and there is nothing better to go
on. What is not acceptable is losing the distinction: a visual match recorded
as if the hardware had been identified turns a guess into a fact the next
person reads as verified.


``custom`` is not a weaker match — it is the absence of one
--------------------------------------------------------------
The other three methods all answer "why do we think this physical device is
that recipe?". ``custom`` answers a different question entirely: the user
declared a mapping themselves, and no evidence ties their hardware to the
recipe's wiring, supply or interpretation contract.

That distinction did not matter while nothing acted on it. It matters now: a
Standard WiringPlan applies the recipe's wiring assumptions to whatever is
actually plugged in. Accepting ``custom`` there would mean telling a user to
wire an unknown board as though it were the qualified one — same pins, same
rail, same required parts — on no better basis than that they picked the entry
from a list.

So ``custom`` remains a supported, first-class path, and it is not a Standard
one. "Mine looks different" must lead somewhere: to another supported recipe,
or to Pro/custom planning. It must never lead to a Standard plan built on
assumptions the hardware was never checked against.

No confidence score
-------------------
There is deliberately no percentage. Nothing measures it, nothing validates
it, and a number would license the UI to say "87% sure" about a judgement that
is really "the user looked at a picture and said yes". The METHOD is the
provenance. A UI that wants to be more careful about visual matches can say so
from the method alone.

Not pushed to the node
----------------------
None of this reaches the ESP32. The node needs a device type and a pin; how a
human decided which recipe that came from is Hub-side bookkeeping for the
future WiringPlan and config-revision history.

Status: the contract is defined and validated here; the WiringPlanner
constructs and verifies these records, and they are persisted verbatim inside
the WiringPlan snapshot on a config revision. See docs/WIRING_PLANNER.md.
"""

from __future__ import annotations

from .model import (
    AUTO_DETECTED,
    CUSTOM,
    EXACT_REFERENCE,
    MATCH_METHODS,
    VISUAL_MATCH,
)

# Evidence kinds, per method. Each is deliberately small: enough to reconstruct
# why the match was made, not a transcript of how the user got there.
#
#   i2c_chip_id     a register value that positively identified the part
#   bus_address     the device ACKed here but could not be identified
#   reference       the user said they own the named reference product
#   visual          the user matched an identification hint
#   user_declared   Pro/custom — the user asserted the mapping outright
I2C_CHIP_ID = "i2c_chip_id"
BUS_ADDRESS = "bus_address"
REFERENCE = "reference"
VISUAL = "visual"
USER_DECLARED = "user_declared"

EVIDENCE_KINDS = (I2C_CHIP_ID, BUS_ADDRESS, REFERENCE, VISUAL, USER_DECLARED)

# Which evidence kinds each method may carry. A visual match cannot produce a
# chip ID; an auto-detection cannot produce "the user said so".
ALLOWED_EVIDENCE = {
    AUTO_DETECTED: (I2C_CHIP_ID, BUS_ADDRESS),
    EXACT_REFERENCE: (REFERENCE,),
    VISUAL_MATCH: (VISUAL,),
    CUSTOM: (USER_DECLARED,),
}

# The methods that constitute evidence a physical device was matched to a
# recipe, and therefore the only ones a Standard plan may act on. See the
# module docstring: ``custom`` is excluded because it is the absence of a
# match, not a weak one.
STANDARD_MATCH_METHODS = (AUTO_DETECTED, EXACT_REFERENCE, VISUAL_MATCH)

# Which methods the HUB establishes and which the USER asserts. Auto-detection
# is the only one backed by something the node measured, so it is the only one
# a client may not simply claim — the hub reconstructs it from its own
# discovery evidence or refuses it.
HUB_ESTABLISHED_METHODS = (AUTO_DETECTED,)
USER_ASSERTED_METHODS = (EXACT_REFERENCE, VISUAL_MATCH, CUSTOM)


def is_standard_eligible_method(method):
    """May a Standard plan be built on a match made this way?"""
    return method in STANDARD_MATCH_METHODS


def requires_hub_evidence(method):
    """Must the hub verify this itself rather than take the client's word?"""
    return method in HUB_ESTABLISHED_METHODS

# Fields that must never be persisted here. Listed explicitly because each one
# has an obvious-looking justification at the moment someone adds it.
#
#   confidence      invented certainty (see module docstring)
#   answers         a full question/answer transcript is user research, not
#                   provenance, and it ages into noise nobody can act on
#   screenshot      an image is not a fact about hardware
#   seller          identifies a listing, not a hardware class, and rots
FORBIDDEN_EVIDENCE_KEYS = ("confidence", "confidence_percent", "score",
                           "answers", "transcript", "screenshot", "image",
                           "seller", "listing_url", "price")


def match_provenance(recipe_id, recipe_version, method, evidence):
    """Build one installation match record.

    ``evidence`` is a small structured dict whose ``kind`` says how to read
    the rest — see ALLOWED_EVIDENCE.
    """
    record = {
        "recipe_id": recipe_id,
        "recipe_version": recipe_version,
        "match_method": method,
        "match_evidence": dict(evidence or {}),
    }
    problems = validate_provenance(record)
    if problems:
        raise ValueError("; ".join(problems))
    return record


def validate_provenance(record):
    """Structural validation of a match record. Returns a list of problems."""
    problems = []
    method = record.get("match_method")

    if method not in MATCH_METHODS:
        problems.append(f"unknown match method: {method!r}")
        return problems

    version = record.get("recipe_version")
    if not isinstance(version, int) or version < 1:
        problems.append("recipe_version must be a positive integer")

    evidence = record.get("match_evidence")
    if not isinstance(evidence, dict):
        problems.append("match_evidence must be an object")
        return problems

    for key in FORBIDDEN_EVIDENCE_KEYS:
        if key in evidence:
            problems.append(
                f"match_evidence may not carry {key!r} — provenance records "
                f"the method, never a confidence or a transcript"
            )

    kind = evidence.get("kind")
    if kind is None:
        problems.append("match_evidence needs a 'kind'")
    elif kind not in EVIDENCE_KINDS:
        problems.append(f"unknown evidence kind: {kind!r}")
    elif kind not in ALLOWED_EVIDENCE[method]:
        problems.append(
            f"evidence kind {kind!r} cannot support match method {method!r}"
        )

    return problems


def is_verified_identification(record):
    """Did a machine establish this, or did a person decide it?

    The one question a UI actually needs from provenance, and the reason the
    method is kept rather than collapsed into a boolean at write time — the
    boolean is derivable, the method is not.
    """
    return record.get("match_method") == AUTO_DETECTED

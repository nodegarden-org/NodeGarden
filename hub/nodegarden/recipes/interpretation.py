"""Interpretation contracts — the product half of "this reading means something".

Two modules share this subject and they are NOT duplicates:

  analog.interpretation      RUNTIME state. Given a device type, an applied
                             config and the node's own flags, is this
                             measurement READY / CALIBRATION_REQUIRED /
                             SCALING_REQUIRED? Alerts and health read that.
  recipes.interpretation     PRODUCT contract. What does the shared
                             interpretation wizard say, in what units, with
                             which reference values? The UI reads this.

The runtime module stays the authority on state; this module is bound to it by
test (a calibration profile's device type must be in CALIBRATED_TYPES, a
scaling profile's in SCALED_TYPES). Neither restates the other.


Keyed by device_type, referenced by recipe
------------------------------------------
Profiles are keyed by ``device_type``, not by recipe, and this is load-bearing.
Three recipes resolve to ``analog_ec``; a node's config records only the device
type, so if each EC recipe carried its own calibration copy the frontend would
have no way to choose between them. The recipe REFERENCES the profile and may
not contradict it — tested in test_sensor_recipes.py.

When match provenance is persisted (next pass), recipe_id becomes recoverable
per device and this could legitimately become per-recipe. Until then, keying by
anything the node does not store would be inventing a lookup that cannot run.

The shape mirrors the frontend's ``SensorInterpretationProfile`` field for
field, so ``profileFromRecipe`` in the frontend is a rename, not a translation.
"""

from __future__ import annotations

from ..analog.interpretation import CALIBRATED_TYPES, SCALED_TYPES

# Interpretation kinds. READY needs no profile at all — nothing is asked of
# the user, so there is no wizard to configure.
READY = "ready"
CALIBRATION = "calibration"
SCALING = "scaling"

INTERPRETATION_KINDS = (READY, CALIBRATION, SCALING)

# EC canonical/display split, restated nowhere else on the hub. 1.413 reaching
# storage as 1.413 µS/cm instead of 1413 is a 1000x calibration error that
# looks entirely plausible on screen, which is why the conversion has exactly
# one home per layer.
EC_CANONICAL_UNIT = "µS/cm"
EC_DISPLAY_UNIT = "mS/cm"

# 1.413 and 2.760 mS/cm bracket normal hydroponic nutrient strength. The
# 12.88 mS/cm seawater standard is deliberately absent: calibrating a garden
# probe against it puts both reference points outside the range the probe will
# ever work in.
EC_REFERENCE_PRESETS = (1413, 2760)
PH_REFERENCE_PRESETS = (4.0, 7.0, 10.0)


def reference_input(label, helper, *, display_unit, canonical_unit,
                    input_step, presets=(), allow_custom=True):
    """The reference-value control for a calibration wizard.

    ONE control. There is deliberately no "did that number come off a bottle
    or a handheld meter?" step: NodeGarden does not need to know, and asking
    adds a decision that changes nothing downstream.

    ``presets`` are CANONICAL values. The UI renders them in display units.
    """
    return {
        "label": label,
        "helper": helper,
        "display_unit": display_unit,
        "canonical_unit": canonical_unit,
        "input_step": input_step,
        "presets": list(presets),
        "allow_custom": allow_custom,
    }


def point(title, instruction, *, fixed_value=None, fixed_value_label=None,
          anchor_key=None):
    """One of the two references the wizard captures.

    ``fixed_value`` is a semantic anchor the user does NOT type — soil dry is
    0 %, wet is 100 %. The user puts the probe in dry soil; they do not enter
    a number for what "dry" means.
    """
    return {
        "title": title,
        "instruction": instruction,
        "fixed_value": fixed_value,
        "fixed_value_label": fixed_value_label,
        "anchor_key": anchor_key,
    }


def profile(device_type, kind, *, title, subtitle, start_label, apply_label,
            lede, preparation, points, reference, trail_labels, review_copy,
            result_pending_copy):
    if kind not in INTERPRETATION_KINDS:
        raise ValueError(f"unknown interpretation kind: {kind}")
    return {
        "device_type": device_type,
        "kind": kind,
        "title": title,
        "subtitle": subtitle,
        "start_label": start_label,
        "apply_label": apply_label,
        "lede": lede,
        "preparation": list(preparation),
        "points": list(points),
        "reference": reference,
        "trail_labels": list(trail_labels),
        "review_copy": review_copy,
        "result_pending_copy": result_pending_copy,
    }


# ── Reference controls ─────────────────────────────────────────

PH_REFERENCE = reference_input(
    "Reference pH",
    "Use the value printed on your calibration solution.",
    display_unit="pH",
    canonical_unit="pH",
    input_step="0.01",
    presets=PH_REFERENCE_PRESETS,
)

EC_REFERENCE = reference_input(
    "Reference EC",
    "Use the value printed on your calibration solution, or enter the reading "
    "from a trusted handheld EC meter.",
    display_unit=EC_DISPLAY_UNIT,
    canonical_unit=EC_CANONICAL_UNIT,
    input_step="0.001",
    presets=EC_REFERENCE_PRESETS,
)


# ── Profiles ───────────────────────────────────────────────────

_PH_PROFILE = profile(
    "analog_ph", CALIBRATION,
    title="Calibrate pH probe",
    subtitle="Two-point calibration",
    start_label="Start calibration",
    apply_label="Save and request apply",
    lede=(
        "Calibration teaches this probe how its signal maps to real pH "
        "readings. You will place it in two reference solutions of known "
        "value; NodeGarden waits until the reading settles before capturing "
        "each point."
    ),
    preparation=[
        "Rinse the probe with clean water and shake off the excess.",
        "Place it in your first reference solution.",
        "Wait for the reading to settle, then confirm the solution's value.",
        "Repeat with a second solution of a different value.",
    ],
    points=[
        point(
            "First reference",
            "Place the probe in your first reference solution and let the "
            "reading settle.",
        ),
        point(
            "Second reference",
            "Rinse the probe, place it in a second solution of a different "
            "value, and let the reading settle.",
        ),
    ],
    reference=PH_REFERENCE,
    trail_labels=["First reference", "Second reference"],
    review_copy=(
        "Both reference points are captured. Saving sends the new calibration "
        "to the node; it applies once the node confirms."
    ),
    result_pending_copy=(
        "The node has been asked to apply this calibration. It becomes active "
        "once the node acknowledges it."
    ),
)

# EC is the same interaction with conductivity vocabulary. Raw ADC goes
# straight to EC through the two-point linear fit: no TDS ppm intermediate, no
# vendor conversion factor. A budget "TDS" module is a conductivity sensor with
# a marketing name, and calibrating it empirically against a known EC is what
# makes its output EC rather than an estimate of someone else's ppm scale.
_EC_PROFILE = profile(
    "analog_ec", CALIBRATION,
    title="Calibrate EC probe",
    subtitle="Two-point calibration",
    start_label="Start calibration",
    apply_label="Save and request apply",
    lede=(
        "Calibration teaches this probe how its signal maps to real "
        "conductivity readings. You will place it in two liquids of known EC; "
        "NodeGarden waits until the reading settles before capturing each "
        "point."
    ),
    preparation=[
        "Rinse the probe with clean water and shake off the excess.",
        "Place it in your first liquid of known EC.",
        # No automatic temperature compensation exists. Calibrating at the
        # temperature the probe will actually work at is the honest mitigation,
        # and it is a preparation instruction rather than a footnote because it
        # is the difference between a usable reading and a plausible wrong one.
        "Let it reach the temperature it normally operates at, then confirm "
        "the value.",
        "Repeat with a second liquid of a different EC.",
    ],
    points=[
        point(
            "First reference",
            "Place the probe in your first liquid and let the reading settle. "
            "Enter the known EC of the liquid the probe is in.",
        ),
        point(
            "Second reference",
            "Rinse the probe, place it in a liquid of clearly different EC, "
            "and let the reading settle.",
        ),
    ],
    reference=EC_REFERENCE,
    trail_labels=["First reference", "Second reference"],
    review_copy=(
        "Both reference points are captured. Saving sends the new calibration "
        "to the node; it applies once the node confirms."
    ),
    result_pending_copy=(
        "The node has been asked to apply this calibration. It becomes active "
        "once the node acknowledges it."
    ),
)

# Soil: the same interaction in scaling mode. Both references are fixed
# anchors, so there is no reference control at all. Either physical direction
# is fine — capacitive sensors read higher when dry, resistive ones the other
# way, and the hub pairs each captured raw with its own anchor.
_SOIL_PROFILE = profile(
    "analog_soil", SCALING,
    title="Set moisture range",
    subtitle="Dry and wet reference",
    start_label="Start setting the range",
    apply_label="Save moisture range",
    lede=(
        "This teaches NodeGarden what dry and wet mean for this sensor. You "
        "will capture the sensor's reading in each condition; NodeGarden turns "
        "the two into a moisture percentage."
    ),
    preparation=[
        "Have the probe in dry soil (or clean and dry in air) for the first "
        "reading.",
        "Have water or thoroughly wet soil ready for the second.",
        "The sensor reports on its normal reading interval — each capture "
        "waits for a fresh reading.",
    ],
    points=[
        point(
            "Dry reference",
            "Place the probe in dry soil and wait for the next reading before "
            "capturing.",
            fixed_value=0, fixed_value_label="0% moisture", anchor_key="dry",
        ),
        point(
            "Wet reference",
            "Fully wet the soil or submerge the probe tip and wait for the "
            "next reading before capturing.",
            fixed_value=100, fixed_value_label="100% moisture",
            anchor_key="wet",
        ),
    ],
    reference=None,
    trail_labels=["Dry reference", "Wet reference"],
    review_copy=(
        "Both references are captured. Saving pushes a new configuration to "
        "the node; moisture readings start once the node applies it."
    ),
    result_pending_copy=(
        "The moisture range was saved as the desired configuration. It takes "
        "effect once the node applies that revision."
    ),
)

# Generic analog: same scaling interaction, but the outputs are the user's own.
# They choose what low and high should mean and in which unit, so the reference
# values are editable rather than fixed. No Standard recipe uses this — it is
# the Pro/custom path, and it has a profile because the wizard still has to
# work when someone takes it.
_GENERIC_PROFILE = profile(
    "generic_analog", SCALING,
    title="Set output range",
    subtitle="Low and high reference",
    start_label="Start setting the range",
    apply_label="Save output range",
    lede=(
        "This teaches NodeGarden how to turn this sensor's signal into useful "
        "values. You will capture its reading at two known conditions and say "
        "what each one should read."
    ),
    preparation=[
        "Know what value the sensor should report at each of the two "
        "conditions.",
        "Be able to put the sensor into both conditions.",
        "The sensor reports on its normal reading interval — each capture "
        "waits for a fresh reading.",
    ],
    points=[
        point(
            "Low reference",
            "Put the sensor at its low reference condition and wait for the "
            "next reading.",
            anchor_key="dry",
        ),
        point(
            "High reference",
            "Put the sensor at its high reference condition and wait for the "
            "next reading.",
            anchor_key="wet",
        ),
    ],
    # Supplied by the caller — the unit is user-defined, so no catalog value
    # would be honest here.
    reference=None,
    trail_labels=["Low reference", "High reference"],
    review_copy=(
        "Both references are captured. Saving pushes a new configuration to "
        "the node; scaled readings start once the node applies it."
    ),
    result_pending_copy=(
        "The output range was saved as the desired configuration. It takes "
        "effect once the node applies that revision."
    ),
)


INTERPRETATION_PROFILES = {
    "analog_ph": _PH_PROFILE,
    "analog_ec": _EC_PROFILE,
    "analog_soil": _SOIL_PROFILE,
    "generic_analog": _GENERIC_PROFILE,
}


def interpretation_for(device_type):
    """The interpretation contract for a device type.

    Returns a READY marker for anything that needs nothing from the user —
    a BME280 has no wizard, and None would force every caller to re-derive
    that fact.
    """
    found = INTERPRETATION_PROFILES.get(device_type)
    if found is not None:
        return found
    return {"device_type": device_type, "kind": READY}


def expected_kind(device_type):
    """The kind the RUNTIME state model implies for this device type.

    The binding that stops the two interpretation modules drifting: whatever
    copy this file carries, the kind has to agree with what
    analog.interpretation will actually demand of the user.
    """
    if device_type in CALIBRATED_TYPES:
        return CALIBRATION
    if device_type in SCALED_TYPES:
        return SCALING
    return READY

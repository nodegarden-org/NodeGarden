/**
 * Analog scaling contract.
 *
 * ANCHOR CONTRACT: a scalable analog device's `v_min`/`v_max` params are RAW
 * ADC COUNTS (0–4095), not volts. The firmware maps the raw count straight
 * against them — `t = (raw - v_min) / (v_max - v_min)` — with no raw→voltage
 * conversion anywhere (see firmware/src/drivers/analog_scale.h). The "v" in
 * the names is a historical wart, pinned by contract rather than renamed.
 *
 * An earlier frontend helper converted raw ADC to volts before writing
 * v_min/v_max, putting ~0.16–3.30 into fields the firmware reads as counts:
 * the whole 0–4095 span collapsed into the first four counts of the range, so
 * every reading clamped to one end of the output scale. There is deliberately
 * no rawToVolts helper here any more, and no frontend path builds these params
 * at all — the hub derives them from anchors captured on the running node
 * (POST .../analog-scaling/apply). Onboarding provisions these devices
 * unscaled; see lib/configBuilder.ts.
 */

/** 12-bit ADC full scale. Raw anchors are counts within 0..ADC_MAX. */
export const ADC_MAX = 4095;

/**
 * Analog types whose semantic value comes from a scaling range rather than a
 * calibration record. Mirrors the hub's SCALED_TYPES.
 */
export const ANALOG_SCALING_TYPES = new Set(["generic_analog", "analog_soil"]);

/** Config params the firmware expects. v_min/v_max are RAW ADC counts. */
export type AnalogParams = {
  v_min: number;
  v_max: number;
  out_min: number;
  out_max: number;
  unit: string;
};

/**
 * True when a value is a plausible raw ADC anchor. Used by the contract test
 * that binds frontend output to the firmware's 0..4095 count domain — a volts
 * value (0.16…3.30) fails it, which is exactly the regression being pinned.
 */
export function isRawAdcAnchor(value: unknown): boolean {
  return (
    typeof value === "number" &&
    Number.isFinite(value) &&
    Number.isInteger(value) &&
    value >= 0 &&
    value <= ADC_MAX
  );
}

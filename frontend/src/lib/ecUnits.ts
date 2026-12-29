/**
 * Electrical conductivity units.
 *
 * CANONICAL unit — firmware, API, storage, alert thresholds: µS/cm.
 * DISPLAY unit for reference values people read off a bottle or a handheld
 * meter: mS/cm.
 *
 * 1 mS/cm = 1000 µS/cm.
 *
 * Every crossing between the two goes through this module. Nothing may push a
 * presentation number into a canonical field: "1.413" reaching the API as
 * 1.413 µS/cm instead of 1413 µS/cm is a 1000× calibration error that looks
 * perfectly plausible on screen.
 */

export const EC_CANONICAL_UNIT = "µS/cm";
export const EC_DISPLAY_UNIT = "mS/cm";

const MICRO_PER_MILLI = 1000;

/** Display (mS/cm) → canonical (µS/cm). */
export function ecDisplayToCanonical(millisiemens: number): number {
  // Round to whole µS/cm: the canonical unit has no meaningful sub-unit
  // precision, and this keeps float noise (1.72 * 1000 = 1719.9999…) out of
  // persisted coefficients.
  return Math.round(millisiemens * MICRO_PER_MILLI);
}

/** Canonical (µS/cm) → display (mS/cm). */
export function ecCanonicalToDisplay(microsiemens: number): number {
  return microsiemens / MICRO_PER_MILLI;
}

/** Format a canonical µS/cm value for display, e.g. 1413 → "1.413". */
export function formatEcDisplay(microsiemens: number): string {
  return trimNumber(ecCanonicalToDisplay(microsiemens));
}

/**
 * Recommended EC reference solutions, canonical µS/cm.
 *
 * 1.413 and 2.760 mS/cm are the two standards that bracket normal hydroponic
 * nutrient strength. 12.88 mS/cm is a seawater-range standard: calibrating a
 * garden probe against it puts both reference points far outside the range the
 * probe will actually operate in, so it is deliberately not offered.
 */
export const EC_REFERENCE_PRESETS_CANONICAL = [1413, 2760] as const;

/** pH reference buffers. pH is dimensionless — no unit conversion exists. */
export const PH_REFERENCE_PRESETS = [4.0, 7.0, 10.0] as const;

function trimNumber(value: number): string {
  // Keep meaningful precision (1.413) without trailing zeros (2.760 → "2.76").
  return String(Number(value.toFixed(4)));
}

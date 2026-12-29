export type PreviewPoint = { reference_value: number; raw_adc: number };

export function computeCalibrationPreview(
  first: PreviewPoint,
  second: PreviewPoint,
): { valid: boolean; slope: number; offset: number } {
  const denominator = first.raw_adc - second.raw_adc;
  if (denominator === 0) return { valid: false, slope: 0, offset: 0 };
  const slope = (first.reference_value - second.reference_value) / denominator;
  return {
    valid: true,
    slope,
    offset: first.reference_value - slope * first.raw_adc,
  };
}

export function calibrationCandidateCopy(
  status: string,
  hasActiveCalibration: boolean,
): { phase: "pending" | "active" | "invalid"; title: string; activeTruth: string } {
  if (status === "active") return {
    phase: "active",
    title: "The node confirmed the new calibration",
    activeTruth: "The server-returned candidate is now active after REST reconciliation.",
  };
  if (status === "invalid") return {
    phase: "invalid",
    title: "The node rejected the new calibration",
    activeTruth: hasActiveCalibration
      ? "The previous active calibration remains in use."
      : "No active calibration was removed.",
  };
  return {
    phase: "pending",
    title: "New calibration saved; waiting for the node to apply it",
    activeTruth: hasActiveCalibration
      ? "The previous active calibration remains in use."
      : "The candidate is not active yet.",
  };
}

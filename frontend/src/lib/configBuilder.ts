import type { WizardData } from "../features/onboarding/OnboardingWizard";
import type { ConfigPayload } from "../api/nodeConfig";
import type { WiringPlanRequest } from "../api/wiringPlan";

/**
 * Build the config payload from wizard state.
 *
 * Sensors travel as `wiring_request` — the same physical device requests the
 * plan preview was built from. The hub recomputes the plan and OWNS the
 * resulting `devices` and `intervals`, so both are sent empty; a payload
 * carrying both is refused rather than silently having one discarded.
 *
 * This is why nothing here maps a device to a pin any more. The previous
 * version projected the board profile's retired device→pin table into
 * `devices`, which made the frontend a second pin authority — one that could
 * disagree with the planner, and would, because nobody runs a test against a
 * wizard's guess. That table no longer exists on either side.
 */
export function buildConfigPayload(
  data: WizardData,
  hasCamera: boolean,
  wiringRequest: WiringPlanRequest | null,
  /**
   * The identity of the plan the user was last shown, straight from the
   * preview response. The hub replans on apply and refuses when the wiring no
   * longer matches this — which is the only thing standing between "the
   * diagram you followed" and "the config that was stored".
   *
   * Opaque here on purpose. Deciding what counts as the same wiring is
   * hardware knowledge, and the frontend does not hold any.
   */
  expectedPlanFingerprint: string | null = null,
): ConfigPayload {
  const camera: ConfigPayload["camera"] = hasCamera
    ? {
        snapshot_resolution: data.snapshotResolution,
        storage_mode: data.storageMode,
        snapshot_interval: data.snapshotInterval,
        stream_resolution: data.streamResolution,
      }
    : null;

  const payload: ConfigPayload = {
    // Alpha onboarding is wired-only: no battery rail, no USB detect, no
    // sleep-between-measurements. Battery setup is a separate decision.
    power_policy: data.powerPolicy,
    sbm_enabled: false,
    power_io: {
      battery_adc_pin: null,
      battery_voltage_divider: null,
      usb_detect_pin: null,
    },
    battery_curve: null,
    devices: {},
    intervals: {},
    camera,
  };

  // Absent rather than empty when there are no sensors: an empty planner
  // request is refused (`empty_plan_request`), and a camera node with no
  // sensors is a legitimate config, not a failed plan.
  if (wiringRequest && wiringRequest.devices.length > 0) {
    payload.wiring_request = wiringRequest;
    if (expectedPlanFingerprint) {
      payload.expected_plan_fingerprint = expectedPlanFingerprint;
    }
  }
  return payload;
}

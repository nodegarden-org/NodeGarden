import { apiJsonRequest } from "./client";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type BoardProfileSummary = {
  board_profile_id: string;
  profile_key: string;
  display_name: string;
  /** The concrete physical board this profile means, e.g. "DOIT ESP32 DEVKIT V1 (30-pin)". */
  reference_layout: string | null;
  has_camera: boolean;
  i2c_sda_pin: number | null;
  i2c_scl_pin: number | null;
  deep_sleep_current_ua: number | null;
};

/**
 * Why a pin is not simply available.
 *
 * hard                — structurally impossible; never offered, in any mode.
 * standard_exclusion  — possible, but Standard Mode will not hand it out.
 * pro_warning         — same availability today; phrased as a recommendation.
 * conditional         — depends on a runtime fact (`condition`) about the node.
 */
export type RestrictionSeverity =
  | "hard"
  | "standard_exclusion"
  | "pro_warning"
  | "conditional";

export type PinRestriction = {
  code: string;
  severity: RestrictionSeverity;
  reason: string;
  condition: { fact: string; equals: boolean } | null;
};

/**
 * One physically exposed header pin.
 *
 * Every GPIO the board brings out appears here, including ones NodeGarden
 * will not offer — those carry restrictions. An absent entry means the pin
 * does not exist on this board at all.
 *
 * `types` is the legacy Standard-Mode projection kept for the current pin
 * editor: it is empty for any pin with an active restriction. New code should
 * read the explicit capabilities and restrictions instead.
 */
export type PinCapability = {
  gpio: number;
  /** Printed silkscreen label — what the user actually looks for. */
  label: string;
  adc: "adc1" | "adc2" | null;
  adc_channel: string | null;
  analog_in: boolean;
  digital_in: boolean;
  digital_out: boolean;
  /**
   * Whether the pad has internal pull resistors at all. On the ESP32 this
   * tracks the output driver exactly — GPIO34-39 have neither — but it is a
   * separate fact because a passive dry contact is unreadable without it, and
   * "can this pin drive a line" is not the question that answers.
   */
  internal_pull: boolean;
  strapping: boolean;
  note: string | null;
  restrictions: PinRestriction[];
  types: string[];
};

export type PowerRail = {
  rail: string;
  labels: string[];
  nominal_v: number;
  pin_count: number;
  note?: string;
};

/** Ordered board preference per resource class — which pin to spend first. */
export type PreferredResources = {
  analog: number[];
  onewire: number[];
  digital: number[];
};

/**
 * Whether the Standard WiringPlanner will plan for this board at all.
 *
 * Served on the board so a client can tell before it asks. The ESP32-CAM is
 * the case: a UI that has to POST a plan request to discover the board is
 * unplannable has already shown the wrong screen. `reason` is a code to branch
 * on; `note` is the sentence a person reads.
 */
export type StandardPlanning = {
  enabled: boolean;
  reason: string | null;
  note: string | null;
};

export type BoardProfileDetail = BoardProfileSummary & {
  pin_map: Record<string, PinCapability>;
  power_rails: PowerRail[] | null;
  preferred_resources: PreferredResources | null;
  power_defaults: {
    battery_adc_pin: number | null;
    battery_voltage_divider: number | null;
    usb_detect_pin: number | null;
  };
  standard_planning: StandardPlanning | null;
};

// ---------------------------------------------------------------------------
// Queries
// ---------------------------------------------------------------------------

export function getBoardProfiles() {
  return apiJsonRequest<{ items: BoardProfileSummary[] }>("/board-profiles");
}

export function getBoardProfile(profileId: string) {
  return apiJsonRequest<BoardProfileDetail>(`/board-profiles/${profileId}`);
}

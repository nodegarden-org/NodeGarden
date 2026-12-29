/**
 * Help someone recognise the board in their hand.
 *
 * This is presentation only. Every hardware fact — pins, buses, power policy,
 * camera support — belongs to the board profile the hub owns, and nothing
 * here participates in that: no pin numbers, no capability logic, no second
 * opinion about what a board can do. The pin *count* is here because it is
 * the one thing a beginner can check by looking, and it is the fastest way to
 * tell a 30-pin DevKit from a 38-pin one.
 *
 * A board profile with no entry still appears in the picker under its own
 * display name. Missing guidance means less help, never a missing board.
 */

export type BoardGuidance = {
  /** Total pins, countable by eye. */
  pinCount: number;
  /** One distinguishing phrase, shown beside the name. */
  hint: string;
  /** Fuller description, shown under "I'm not sure which board I have". */
  recognise: string;
  /**
   * What this board is FOR, when that is not "a normal sensor node".
   *
   * Presentation only, and deliberately blunt: a board whose GPIOs are
   * almost entirely spoken for must not look like a general-purpose choice
   * sitting beside the DevKits. The constraint itself is the hub's —
   * `standard_planning.enabled = false`, reason `board_resources_reserved` —
   * and nothing here decides it.
   */
  role?: string;
};

const GUIDANCE: Record<string, BoardGuidance> = {
  bp_devkit30: {
    pinCount: 30,
    hint: "15 pins per side",
    recognise:
      "the shorter of the two common DevKits, with 15 pins down each side. " +
      "The USB socket is usually micro-USB.",
  },
  bp_devkit38: {
    pinCount: 38,
    hint: "19 pins per side",
    recognise:
      "the longer DevKit, with 19 pins down each side. Otherwise it looks " +
      "very much like the 30-pin board.",
  },
  bp_firebeetle: {
    pinCount: 32,
    hint: "DFRobot, battery connector",
    recognise:
      "smaller and darker than a DevKit, printed with the DFRobot logo, and " +
      "with a white two-pin battery socket on the underside.",
  },
  bp_esp32cam: {
    pinCount: 16,
    hint: "camera ribbon socket, microSD slot",
    role: "Camera only",
    recognise:
      "unmistakable: a small board with a flat ribbon socket for the camera " +
      "module on top and a microSD slot beneath it, 8 pins down each side, " +
      "and no USB socket at all — it needs a separate USB-to-serial adapter " +
      "to flash. It runs a camera and nothing else; its pins are taken.",
  },
};

/**
 * Board profiles offered on the standard flash path.
 *
 * ESP32-CAM was absent while camera firmware did not exist. It does now, and
 * it has been accepted on a physical AI-Thinker board, so hiding it would
 * withhold the one thing that hardware qualified.
 *
 * It is offered as a CAMERA board, never as a general-purpose sensor node.
 * Its ten exposed GPIOs are almost entirely claimed by the camera bus, the
 * microSD slot, the console and the strapping pins, so the hub keeps
 * `standard_planning.enabled = false` for it with reason
 * `board_resources_reserved`, and the Standard planner still refuses it. That
 * remains the hub's decision; this list only controls whether a person may
 * pick the board they are holding in order to flash it.
 */
const STANDARD_FLASH_BOARDS = new Set([
  "bp_devkit30",
  "bp_devkit38",
  "bp_firebeetle",
  "bp_esp32cam",
]);

export function boardGuidance(boardProfileId: string): BoardGuidance | null {
  return GUIDANCE[boardProfileId] ?? null;
}

export function isStandardFlashBoard(boardProfileId: string): boolean {
  return STANDARD_FLASH_BOARDS.has(boardProfileId);
}

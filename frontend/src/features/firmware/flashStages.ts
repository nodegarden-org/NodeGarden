import type { FlashStage, HubDirectFlashStatus } from "../../api/firmware";

/**
 * How each backend flash stage is presented.
 *
 * Every stage the hub can report is mapped here explicitly. The old renderer
 * fell through a `default:` branch, so `writing_firmware` — the stage a flash
 * spends nearly all its time in — rendered as "Preparing...", and a stage
 * nobody had mapped looked identical to one nobody had reached.
 *
 * `measured` marks the one stage that reports a real percentage. Everything
 * else is indeterminate: it gets an active indicator and elapsed time, never
 * a number. Showing 0% for a phase that has not started counting, or 20% for
 * a write whose true position is unknown, is the defect this replaced.
 */
export type StagePresentation = {
  /** Primary line. Present tense, because it is happening now. */
  label: string;
  /** Secondary line: what is actually going on, for someone who wonders. */
  detail: string;
  measured: boolean;
};

export const FLASH_STAGES: Record<FlashStage, StagePresentation> = {
  preparing: {
    label: "Preparing firmware",
    detail: "Assembling everything this Node needs.",
    measured: false,
  },
  connecting: {
    label: "Connecting to Node",
    detail: "Waiting for the board to answer over USB.",
    measured: false,
  },
  erasing: {
    label: "Erasing old firmware",
    detail: "Clearing the Node's memory. This takes a few seconds.",
    measured: false,
  },
  writing: {
    label: "Writing firmware",
    detail: "Copying the firmware and this Node's settings onto the board.",
    measured: true,
  },
  verifying: {
    label: "Verifying firmware",
    detail: "Reading it back to check every byte arrived.",
    measured: false,
  },
  restarting: {
    label: "Restarting Node",
    detail: "Starting the board on its new firmware.",
    measured: false,
  },
  completed: {
    label: "Firmware installed",
    detail: "The firmware was written and verified.",
    measured: true,
  },
  failed: {
    label: "Flash stopped",
    detail: "The firmware was not installed.",
    measured: false,
  },
};

/** The ordered phases a flash passes through, for a progress checklist. */
export const FLASH_STAGE_SEQUENCE: FlashStage[] = [
  "preparing",
  "connecting",
  "erasing",
  "writing",
  "verifying",
  "restarting",
];

export function presentStage(stage: FlashStage): StagePresentation {
  return FLASH_STAGES[stage] ?? FLASH_STAGES.preparing;
}

/**
 * The percentage to render, or null when there is genuinely nothing to show.
 *
 * Deliberately trusts the hub rather than deriving anything: the hub knows
 * how many bytes went onto the chip and the browser does not. `null` in,
 * `null` out — an indeterminate stage stays indeterminate.
 */
export function displayPercent(status: HubDirectFlashStatus): number | null {
  if (!presentStage(status.stage).measured) return null;
  const value = status.progress_percent;
  if (value === null || value === undefined || !Number.isFinite(value)) {
    return null;
  }
  return Math.max(0, Math.min(100, value));
}

/**
 * What a screen reader should hear for the current state.
 *
 * An indeterminate stage says what it is doing and for how long, because
 * "37%" is not available and silence is worse than either.
 */
export function progressValueText(status: HubDirectFlashStatus): string {
  const percent = displayPercent(status);
  const { label } = presentStage(status.stage);
  if (percent === null) {
    return `${label}, in progress, ${formatElapsed(status.elapsed_seconds)} elapsed`;
  }
  return `${label}, ${Math.round(percent)} percent`;
}

export function formatElapsed(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0s";
  const whole = Math.floor(seconds);
  if (whole < 60) return `${whole}s`;
  const minutes = Math.floor(whole / 60);
  return `${minutes}m ${String(whole % 60).padStart(2, "0")}s`;
}

/** Where a flash got to, for rendering a checklist of phases. */
export function stageStanding(
  stage: FlashStage,
  status: HubDirectFlashStatus,
): "done" | "active" | "pending" | "stopped" {
  if (status.status === "completed") return "done";

  const position = FLASH_STAGE_SEQUENCE.indexOf(stage);
  if (position < 0) return "pending";

  // A terminal `stage` is "failed", which says nothing about how far the
  // flash got — `reached_stage` does. Without it every phase reads "waiting"
  // on a failure, including the ones that plainly happened.
  const reached = FLASH_STAGE_SEQUENCE.indexOf(
    status.status === "failed" ? status.reached_stage : status.stage,
  );
  if (reached < 0) return "pending";

  if (position < reached) return "done";

  // The phase it stopped in is named as such rather than left "in progress":
  // nothing is in progress any more.
  if (position === reached) {
    return status.status === "failed" ? "stopped" : "active";
  }
  return "pending";
}

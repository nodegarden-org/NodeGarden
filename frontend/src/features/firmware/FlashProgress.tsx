import type { HubDirectFlashStatus } from "../../api/firmware";
import {
  FLASH_STAGE_SEQUENCE,
  displayPercent,
  formatElapsed,
  presentStage,
  progressValueText,
  stageStanding,
} from "./flashStages";

type Props = {
  status: HubDirectFlashStatus;
};

/**
 * What the flash is doing, right now.
 *
 * State first: the phase is the headline, and a percentage appears only for
 * the one phase that measures itself. An indeterminate phase gets a moving
 * indicator and an elapsed time — enough to show the flash is alive without
 * inventing a position it does not have.
 *
 * The bar is never the only source of the information: the stage and the
 * percentage are both text, and the whole region is a live region so a
 * screen-reader user hears each transition instead of a silent bar.
 */
export function FlashProgress({ status }: Props) {
  const stage = presentStage(status.stage);
  const percent = displayPercent(status);
  const measured = percent !== null;
  const running = status.status === "running";

  return (
    <div className="fp-progress">
      {/* Once a flash is over, the outcome card owns the headline and the
          bar has nothing left to report. Leaving an indeterminate indicator
          sweeping after a failure implies work is still happening. */}
      {running && (
        <>
          <div className="fp-progress-header">
            <span className="fp-progress-phase" aria-live="polite">
              {stage.label}
            </span>
            {measured ? (
              <span className="fp-progress-pct">{Math.round(percent)}%</span>
            ) : (
              <span className="fp-progress-elapsed">
                {formatElapsed(status.elapsed_seconds)}
              </span>
            )}
          </div>

          {measured ? (
            <progress
              className="fp-progress-meter"
              max={100}
              value={percent}
              aria-valuetext={progressValueText(status)}
            >
              {Math.round(percent)}%
            </progress>
          ) : (
            <div
              className="fp-progress-indeterminate"
              role="progressbar"
              aria-valuetext={progressValueText(status)}
              aria-label={stage.label}
            />
          )}

          <p className="fp-progress-msg">{stage.detail}</p>
        </>
      )}

      <ol className="fp-stage-list">
        {FLASH_STAGE_SEQUENCE.map((step) => {
          const standing = stageStanding(step, status);
          return (
            <li
              key={step}
              className={`fp-stage fp-stage--${standing}`}
              aria-current={standing === "active" ? "step" : undefined}
            >
              <span className="fp-stage-name">{presentStage(step).label}</span>
              <span className="fp-stage-standing">
                {standing === "done"
                  ? "done"
                  : standing === "active"
                    ? "in progress"
                    : standing === "stopped"
                      ? "stopped here"
                      : "waiting"}
              </span>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

import { useState } from "react";
import type { FlashFailure } from "../../api/firmware";

type Props = {
  failure: FlashFailure;
  technicalLog: string[];
  onRetry: () => void;
};

/**
 * A flash that stopped, explained.
 *
 * The primary copy is the hub's classified message and its one next action.
 * esptool's own output is kept, but behind a disclosure — a grower reading
 * "CalledProcessError: Command '['/usr/bin/python3', '-m', 'esptool', ...]'"
 * learns nothing and reasonably concludes they broke something.
 *
 * When the erase completed, the warning is stronger, because the fact is
 * stronger: that Node will not start up until a flash finishes.
 */
export function FlashFailureNotice({ failure, technicalLog, onRetry }: Props) {
  const [showTechnical, setShowTechnical] = useState(false);

  return (
    <div className="fp-outcome fp-outcome--error" role="alert">
      <h3>{failure.message}</h3>

      {failure.node_needs_reflash && (
        <p className="fp-outcome-warning">
          The Node will not start up until firmware has been installed
          successfully. Flashing it again is safe.
        </p>
      )}

      <p className="fp-outcome-action">{failure.next_action}</p>

      <div className="fp-outcome-actions">
        <button className="fp-flash-btn" type="button" onClick={onRetry}>
          Try again
        </button>
        {technicalLog.length > 0 && (
          <button
            type="button"
            className="fp-link-btn"
            aria-expanded={showTechnical}
            aria-controls="fp-technical-details"
            onClick={() => setShowTechnical((value) => !value)}
          >
            {showTechnical ? "Hide technical details" : "Technical details"}
          </button>
        )}
      </div>

      {showTechnical && (
        <pre id="fp-technical-details" className="fp-technical">
          {technicalLog.join("\n")}
        </pre>
      )}
    </div>
  );
}

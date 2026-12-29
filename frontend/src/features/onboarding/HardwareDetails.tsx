/**
 * What the supported hardware looks like, in the user's hands.
 *
 * A recipe is a compatibility CLASS, not a product. Most of this hardware is
 * unbranded, and the same board ships under a dozen names, so recognition is
 * built from what is physically printed on the module — connectors, terminal
 * patterns, shape — and never from a manufacturer's photo. The tested reference
 * appears underneath as evidence, not as the thing the user has to own.
 *
 * There is deliberately no illustration yet. A borrowed or generic image of
 * "an ESP32" is worse than a sentence describing the connector the user is
 * looking at, because it invites them to match the wrong thing confidently.
 * The WiringGuide pass draws the canonical artwork.
 */

import type { SensorRecipe } from "../../api/sensorRecipes";

/**
 * The identification block for one recipe, plus the escape hatch.
 *
 * `onDeclineLabel` is optional because the same panel is shown in two places:
 * beneath an automatically resolved sensor, where "mine looks different" must
 * stay reachable, and inside a hardware choice, where the choice itself already
 * carries it.
 */
export function HardwareDetails({
  recipe,
  onDecline,
}: {
  recipe: SensorRecipe;
  onDecline?: () => void;
}) {
  const identification = recipe.identification;
  const reference = recipe.reference_hardware.filter(
    (entry) => entry.role === "verified_reference",
  );

  return (
    <div className="ob-hw-details">
      <p className="ob-hw-class">{recipe.compatibility_class_name}</p>

      {identification && (
        <>
          <p className="ob-hw-recognition">{identification.recognition}</p>
          <dl className="ob-hw-facts">
            {identification.form_factor && (
              <div className="ob-hw-fact">
                <dt>Looks like</dt>
                <dd>{identification.form_factor}</dd>
              </div>
            )}
            {identification.connectors.length > 0 && (
              <div className="ob-hw-fact">
                <dt>Connectors</dt>
                <dd>{identification.connectors.join(", ")}</dd>
              </div>
            )}
            {identification.terminal_patterns.length > 0 && (
              <div className="ob-hw-fact">
                <dt>Printed labels</dt>
                <dd>
                  {identification.terminal_patterns.map((pattern) => (
                    <code key={pattern} className="ob-hw-pattern">{pattern}</code>
                  ))}
                </dd>
              </div>
            )}
          </dl>
        </>
      )}

      {/* Constraints are properties of the hardware, not warnings about the
          user's choice — how to keep a probe working, and what it is for. */}
      {recipe.usage_constraints.length > 0 && (
        <ul className="ob-hw-notes">
          {recipe.usage_constraints.map((entry) => (
            <li key={entry.code}>{entry.note}</li>
          ))}
        </ul>
      )}

      {reference.length > 0 && (
        <p className="ob-hw-reference">
          <span className="ob-hw-reference-label">Tested reference</span>{" "}
          {reference.map((entry) => `${entry.manufacturer} ${entry.model}`).join(", ")}
          . Compatible boards from other sellers work the same way — you do not
          need this exact one.
        </p>
      )}

      {onDecline && (
        <button type="button" className="ob-btn ob-btn--ghost ob-hw-decline" onClick={onDecline}>
          Mine looks different
        </button>
      )}
    </div>
  );
}

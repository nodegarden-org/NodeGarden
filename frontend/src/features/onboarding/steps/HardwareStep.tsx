/**
 * Step: the hardware questions that genuinely need an answer.
 *
 * Not a screen listing every selected sensor. A question with one possible
 * answer is not a question, and making someone click through six of them to
 * reach the one real decision buries it.
 *
 * With today's catalog there is exactly one: EC has two qualified Standard
 * hardware classes and nothing in the request distinguishes them. Water
 * temperature, light, soil, low-water and pH each resolve to one class and are
 * settled without asking.
 *
 * The step also owns the honest dead end. "Mine looks different" lands here,
 * and it never becomes a Standard plan on a `custom` match — see
 * `hardwareModel.declineHardware`.
 */

import { useId } from "react";
import type { MeasurementRecipeOption, SensorRecipe } from "../../../api/sensorRecipes";
import { HardwareDetails } from "../HardwareDetails";
import type { OnboardingHardwareState } from "../hardwareModel";
import {
  chooseHardware,
  declineHardware,
  reconsiderHardware,
  toggleMeasurement,
} from "../hardwareModel";
import type { HardwareResolution, MeasurementResolution } from "../hardwareResolution";

type Props = {
  state: OnboardingHardwareState;
  onUpdate: (next: OnboardingHardwareState) => void;
  recipes: SensorRecipe[] | null;
  resolution: HardwareResolution;
  onNext: () => void;
  onBack: () => void;
};

export function HardwareStep({
  state,
  onUpdate,
  recipes,
  resolution,
  onNext,
  onBack,
}: Props) {
  // Every measurement with a real choice behind it, whether or not it has been
  // answered — an answered question must stay visible and changeable rather
  // than vanishing from under the user.
  const questions = resolution.measurements.filter(
    (entry) => entry.status !== "declined" && entry.choices.length > 1,
  );
  const declined = resolution.declined;
  const blocked = declined.length > 0;

  return (
    <div className="ob-step-content">
      <h2>Which sensor do you have?</h2>
      <p className="ob-step-desc">
        A couple of different sensors can answer the same question, and they do
        not connect the same way. Pick the one that looks like yours.
      </p>

      {questions.map((question) => (
        <HardwareQuestion
          key={question.measurement}
          question={question}
          recipes={recipes}
          state={state}
          onUpdate={onUpdate}
        />
      ))}

      {declined.map((entry) => (
        <UnrecognisedHardware
          key={entry.measurement}
          entry={entry}
          onReconsider={() => {
            onUpdate(reconsiderHardware(state, entry.measurement));
            onBack();
          }}
          onDrop={() => {
            onUpdate(toggleMeasurement(state, entry.measurement));
            onBack();
          }}
        />
      ))}

      <div className="ob-nav">
        <button className="ob-btn ob-btn--secondary" onClick={onBack}>Back</button>
        <button
          className="ob-btn ob-btn--primary"
          onClick={onNext}
          disabled={blocked || resolution.openQuestions.length > 0}
        >
          Next
        </button>
      </div>
    </div>
  );
}

function HardwareQuestion({
  question,
  recipes,
  state,
  onUpdate,
}: {
  question: MeasurementResolution;
  recipes: SensorRecipe[] | null;
  state: OnboardingHardwareState;
  onUpdate: (next: OnboardingHardwareState) => void;
}) {
  const groupName = useId();
  const chosen = question.option?.recipe_id ?? null;

  return (
    <fieldset className="ob-hw-question">
      <legend className="ob-hw-legend">
        Which {question.label.toLowerCase()} sensor are you using?
      </legend>
      <div className="ob-hw-cards">
        {question.choices.map((choice) => (
          <HardwareChoiceCard
            key={choice.recipe_id}
            groupName={groupName}
            choice={choice}
            recipe={recipes?.find((entry) => entry.recipe_id === choice.recipe_id)}
            selected={chosen === choice.recipe_id}
            onSelect={() =>
              onUpdate(chooseHardware(state, question.measurement, choice.recipe_id))
            }
          />
        ))}
      </div>
      <button
        type="button"
        className="ob-btn ob-btn--ghost ob-hw-decline"
        onClick={() => onUpdate(declineHardware(state, question.measurement))}
      >
        Mine looks different
      </button>
    </fieldset>
  );
}

/**
 * One hardware compatibility class, as a card.
 *
 * A real radio inside the label: arrow keys move between the options, Space
 * selects, the accessible name is the card's title, and the selected state is
 * carried by the control itself rather than by a background colour.
 */
function HardwareChoiceCard({
  groupName,
  choice,
  recipe,
  selected,
  onSelect,
}: {
  groupName: string;
  choice: MeasurementRecipeOption;
  recipe: SensorRecipe | undefined;
  selected: boolean;
  onSelect: () => void;
}) {
  return (
    <label className={`ob-hw-card ${selected ? "ob-hw-card--on" : ""}`}>
      <input
        type="radio"
        className="ob-hw-radio"
        name={groupName}
        checked={selected}
        onChange={onSelect}
      />
      <span className="ob-hw-card-body">
        <span className="ob-hw-card-title">{choice.beginner_label}</span>
        {/* What it looks like in the hand is the whole decision. Everything a
            catalogue would lead with — model numbers, cell constants — is
            secondary detail, below. */}
        {recipe?.identification && (
          <span className="ob-hw-card-recognition">
            {recipe.identification.recognition}
          </span>
        )}
        {recipe && (
          <details className="ob-summary-details">
            <summary>Hardware details</summary>
            <HardwareDetails recipe={recipe} />
          </details>
        )}
      </span>
    </label>
  );
}

/**
 * The honest dead end.
 *
 * NodeGarden does not recognise the hardware, so it says so and offers the two
 * things that are actually true: pick a supported type, or leave this
 * measurement out for now. It does not quietly apply the recipe anyway on a
 * `custom` match — that would mean telling someone to wire an unknown board as
 * though it were the qualified one.
 */
function UnrecognisedHardware({
  entry,
  onReconsider,
  onDrop,
}: {
  entry: MeasurementResolution;
  onReconsider: () => void;
  onDrop: () => void;
}) {
  return (
    <div className="ob-hw-unrecognised">
      <h3 className="ob-hw-unrecognised-title">
        NodeGarden can't create a guided wiring plan for this hardware yet
      </h3>
      <p className="ob-hint">
        Guided setup only wires hardware it has actually checked, because a
        wiring plan built for a different board can damage a sensor. Supporting
        more hardware is coming — for now, {entry.label.toLowerCase()} can be
        set up with one of the supported types, or left out and added later.
      </p>
      <div className="ob-hw-unrecognised-actions">
        <button type="button" className="ob-btn ob-btn--secondary ob-btn--small" onClick={onReconsider}>
          Look at the supported types again
        </button>
        <button type="button" className="ob-btn ob-btn--ghost" onClick={onDrop}>
          Leave {entry.label.toLowerCase()} out for now
        </button>
      </div>
    </div>
  );
}

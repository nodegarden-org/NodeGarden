/**
 * Step: "What do you want to measure?"
 *
 * The first question of the physical setup, and deliberately not "which
 * sensor?" or "which driver?". A first-time user knows they want to watch the
 * pH of their reservoir; they do not know what `analog_ph` is, and they should
 * not have to.
 *
 * Nothing on this screen names a GPIO, a bus, a device type or a driver. What
 * hardware answers each measurement is resolved beneath it and shown as a calm
 * summary — the user can open it, and does not have to.
 */

import { useState } from "react";
import { LoadingState } from "../../../components/LoadingState";
import type { MeasurementOption, SensorRecipe } from "../../../api/sensorRecipes";
import type { PublicDiscoveredHardware } from "../../../api/nodeDetail";
import type { BoardGate } from "../boardEligibility";
import { BoardGateNotice } from "../BoardGateNotice";
import { HardwareDetails } from "../HardwareDetails";
import type { OnboardingHardwareState } from "../hardwareModel";
import {
  declineHardware,
  INITIAL_HARDWARE_STATE,
  toggleMeasurement,
} from "../hardwareModel";
import type { HardwareResolution } from "../hardwareResolution";

type Props = {
  nodeId: string;
  state: OnboardingHardwareState;
  onUpdate: (next: OnboardingHardwareState) => void;
  catalog: MeasurementOption[] | null;
  catalogLoading: boolean;
  recipes: SensorRecipe[] | null;
  resolution: HardwareResolution;
  discovered: PublicDiscoveredHardware | null;
  gate: BoardGate;
  onNext: () => void;
  onBack: () => void;
};

export function MeasureStep({
  nodeId,
  state,
  onUpdate,
  catalog,
  catalogLoading,
  recipes,
  resolution,
  gate,
  onNext,
  onBack,
}: Props) {
  const secondary = (catalog ?? []).filter((entry) => entry.tier === "show_more");
  const hasSecondarySelected = secondary.some((entry) =>
    state.selectedMeasurements.includes(entry.measurement),
  );
  // A selected item must never be invisible inside a collapsed region. Opening
  // when one is already chosen is derived rather than remembered, so it is
  // right again after Back/Forward without any state to keep in sync.
  const [showMore, setShowMore] = useState(hasSecondarySelected);

  if (gate.state === "identity_required" || gate.state === "not_plannable") {
    return (
      <div className="ob-step-content">
        <BoardGateNotice nodeId={nodeId} gate={gate} />
        <div className="ob-nav">
          <button className="ob-btn ob-btn--secondary" onClick={onBack}>Back</button>
          {/* A board that cannot carry planned sensors can still be named,
              assigned and — on a camera node — configured. An unconfirmed board
              cannot: there is nothing to continue to until it is established. */}
          {gate.state === "not_plannable" && (
            <button
              className="ob-btn ob-btn--primary"
              onClick={() => {
                // Do not carry a discovery seed or earlier selection into a
                // sensor-free config after the board refused guided setup.
                //
                // `sensorFreeChoice` records that this was a DECISION. An empty
                // selection is where every wizard starts, so completeness can
                // only ever key off the explicit flag — never off the emptiness.
                onUpdate({
                  ...INITIAL_HARDWARE_STATE,
                  measurementsSeededFor: nodeId,
                  sensorFreeChoice: true,
                });
                onNext();
              }}
            >
              Continue without sensors
            </button>
          )}
        </div>
      </div>
    );
  }

  if (gate.state === "loading") {
    return <LoadingState message="Checking board support..." />;
  }

  if (catalogLoading || !catalog) {
    return <LoadingState message="Loading measurements..." />;
  }

  const primary = catalog.filter((entry) => entry.tier === "primary");
  const labels = new Map(catalog.map((entry) => [entry.measurement, entry.label]));
  const selectedCount = state.selectedMeasurements.length;

  const toggle = (measurement: string) =>
    onUpdate(toggleMeasurement(state, measurement));

  return (
    <div className="ob-step-content">
      <h2>What do you want to measure?</h2>
      <p className="ob-step-desc">
        Pick everything you want this node to keep an eye on. NodeGarden works
        out which sensors that needs and how to connect them.
      </p>

      <fieldset className="ob-measure-set">
        <legend className="ob-sr-only">What do you want to measure?</legend>
        <div className="ob-measure-grid">
          {primary.map((entry) => (
            <MeasurementChoice
              key={entry.measurement}
              option={entry}
              checked={state.selectedMeasurements.includes(entry.measurement)}
              onToggle={() => toggle(entry.measurement)}
            />
          ))}
        </div>

        <button
          type="button"
          className="ob-disclosure"
          aria-expanded={showMore}
          aria-controls="ob-measure-more"
          onClick={() => setShowMore((open) => !open)}
        >
          <span className="ob-disclosure-caret" aria-hidden="true">
            {showMore ? "−" : "+"}
          </span>
          Show more
          {!showMore && hasSecondarySelected && (
            <span className="ob-disclosure-count">
              {
                secondary.filter((entry) =>
                  state.selectedMeasurements.includes(entry.measurement),
                ).length
              }{" "}
              selected
            </span>
          )}
        </button>

        <div id="ob-measure-more" hidden={!showMore}>
          <div className="ob-measure-grid">
            {secondary.map((entry) => (
              <MeasurementChoice
                key={entry.measurement}
                option={entry}
                checked={state.selectedMeasurements.includes(entry.measurement)}
                onToggle={() => toggle(entry.measurement)}
              />
            ))}
          </div>
        </div>
      </fieldset>

      {resolution.devices.length > 0 && (
        <section className="ob-plan-summary" aria-labelledby="ob-plan-summary-title">
          <h3 id="ob-plan-summary-title" className="ob-summary-title">
            What NodeGarden will set up
          </h3>
          <div className="ob-summary-list">
            {resolution.devices.map((device) => {
              const recipe = recipes?.find(
                (entry) => entry.recipe_id === device.recipe_id,
              );
              return (
                <div key={device.recipe_id} className="ob-summary-item">
                  <div className="ob-summary-head">
                    <span className="ob-summary-name">{device.beginner_label}</span>
                    {device.detected && (
                      <span className="ob-device-detected">Detected</span>
                    )}
                  </div>
                  <p className="ob-summary-meta">
                    Measures{" "}
                    {joinReadable(
                      device.answers.map((entry) => labels.get(entry) ?? entry),
                    ).toLowerCase()}
                    .
                  </p>
                  {/* The chip reports these whether or not they were asked for.
                      Saying so is honest; silently ticking the boxes would
                      overwrite a deliberate choice. */}
                  {device.extras.length > 0 && (
                    <p className="ob-summary-extra">
                      This sensor also measures{" "}
                      {joinReadable(
                        device.extras.map((entry) => labels.get(entry) ?? entry),
                      ).toLowerCase()}
                      .
                    </p>
                  )}
                  {recipe && (
                    <details className="ob-summary-details">
                      <summary>Hardware details</summary>
                      <HardwareDetails
                        recipe={recipe}
                        onDecline={() =>
                          onUpdate(declineHardware(state, device.answers[0]))
                        }
                      />
                    </details>
                  )}
                </div>
              );
            })}
          </div>
        </section>
      )}

      {resolution.declined.length > 0 && (
        <p className="ob-hint ob-summary-declined">
          {joinReadable(resolution.declined.map((entry) => entry.label))} still
          needs a hardware decision — the next step covers it.
        </p>
      )}

      <p className="ob-hint" style={{ marginTop: 12 }}>
        {selectedCount === 0
          ? "Nothing selected yet."
          : `${selectedCount} selected.`}
      </p>

      <div className="ob-nav">
        <button className="ob-btn ob-btn--secondary" onClick={onBack}>Back</button>
        <button
          className="ob-btn ob-btn--primary"
          onClick={onNext}
          disabled={selectedCount === 0}
        >
          Next
        </button>
      </div>
    </div>
  );
}

/**
 * One measurement, as a real checkbox inside its label.
 *
 * Native semantics rather than a styled div: it is reachable by Tab, toggles
 * with Space, announces its own checked state, and the whole row is the hit
 * target. The selected state is carried by the checkbox and a border weight,
 * never by colour alone.
 */
function MeasurementChoice({
  option,
  checked,
  onToggle,
}: {
  option: MeasurementOption;
  checked: boolean;
  onToggle: () => void;
}) {
  return (
    <label
      className={`ob-measure-item ${checked ? "ob-measure-item--on" : ""}`}
    >
      <input
        type="checkbox"
        className="ob-device-checkbox"
        checked={checked}
        onChange={onToggle}
      />
      <span className="ob-measure-body">
        <span className="ob-measure-label">{option.label}</span>
        {option.note && <span className="ob-measure-note">{option.note}</span>}
      </span>
    </label>
  );
}

/** "a, b and c" — the list separator a person would use. */
function joinReadable(items: string[]): string {
  if (items.length === 0) return "";
  if (items.length === 1) return items[0];
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

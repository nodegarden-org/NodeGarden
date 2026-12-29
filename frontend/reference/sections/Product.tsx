import { useState } from "react";
import {
  AssessmentLine,
  Button,
  CameraCard,
  MeasurementBoard,
  ObjectCard,
  StateNotice,
  TechnicalFacts,
  VisualAnchor,
  type DensityPreference,
  type TreatmentPreference,
} from "../../src/design-system";
import { FIXTURE_TIME_ZONE, type GardenFixture } from "../fixtures/gardens";

export function InstrumentsSection({
  garden,
  density,
  treatment,
}: {
  garden: GardenFixture;
  density: DensityPreference;
  treatment: TreatmentPreference;
}) {
  return (
    <section className="gallery-section" id="instruments" aria-labelledby="instruments-title">
      <div className="gallery-section__head">
        <span className="ngds-eyebrow">DS-C01–C05 · Living Instruments rev 0.3 · UX W04.1 / W05.1</span>
        <h2 id="instruments-title" className="gallery-section__title">{garden.name} · Measurements</h2>
        <p className="ngds-helper">
          Fixture readings and history. Every density keeps identity, value and unit, assessment and reason, source and
          freshness. Select a card to open its Expanded presentation; Escape or Close returns focus.
        </p>
      </div>
      <MeasurementBoard
        label={`${garden.name} measurements`}
        measurements={garden.measurements}
        density={density}
        treatment={treatment}
        timeZone={FIXTURE_TIME_ZONE}
      />
    </section>
  );
}

export function ObjectsSection({ garden }: { garden: GardenFixture }) {
  return (
    <section className="gallery-section" id="objects" aria-labelledby="objects-title">
      <div className="gallery-section__head">
        <span className="ngds-eyebrow">DS-C06–C07 · UX V02 / S05</span>
        <h2 id="objects-title" className="gallery-section__title">Visual anchor, assessment and technical facts</h2>
        <p className="ngds-helper">Supplied assessment is authoritative; technical facts are separate. Schematic placeholder art.</p>
      </div>
      <div className="gallery-anchor-row">
        <div className="ngds-panel gallery-panel gallery-anchor-panel">
          <VisualAnchor name={garden.name} art={garden.art} assessment={garden.assessment} description={garden.description} />
        </div>
        <TechnicalFacts title={garden.facts.title} facts={garden.facts.facts}
          note="Backend-provided facts only. Connectivity is not an assessment; no estimated voltage, CPU load or battery." />
      </div>
      <h3 className="gallery-subtitle">Object cards</h3>
      <div className="gallery-grid gallery-grid--objects">
        {[garden.gardenCard, ...garden.systems, ...garden.nodes].map((object) => (
          <ObjectCard key={object.id} object={object} />
        ))}
      </div>
      <h3 className="gallery-subtitle">Assessment presentation</h3>
      <div className="gallery-grid gallery-grid--states">
        <AssessmentLine assessment={{ state: "ok", reason: "Expected monitoring is working" }} />
        <AssessmentLine assessment={{ state: "attention", reason: "Expected reading overdue" }} />
        <AssessmentLine assessment={{ state: "critical", reason: "Above configured critical limit (7.2)" }} />
        <AssessmentLine assessment={{ state: "not_assessed", reason: "No limits configured" }} />
        <AssessmentLine assessment={{ state: "attention", reason: "pH A above limit (unresolved before the hub became unavailable)" }} historical />
      </div>
    </section>
  );
}

export function StatesSection({ garden }: { garden: GardenFixture }) {
  const [retry, setRetry] = useState("A failed read is never shown as an empty list.");
  return (
    <section className="gallery-section" id="states" aria-labelledby="states-title">
      <div className="gallery-section__head">
        <span className="ngds-eyebrow">DS-C08 · UX §16</span>
        <h2 id="states-title" className="gallery-section__title">Camera and content states</h2>
        <p className="ngds-helper">Media is not a numeric measurement. A stored snapshot is not a live view.</p>
      </div>
      <div className="gallery-grid">
        {garden.camera ? (
          <CameraCard camera={garden.camera} />
        ) : (
          <article className="ngds-panel gallery-panel">
            <h3 className="ngds-panel__title">Camera</h3>
            <StateNotice kind="empty" title="No camera in this garden" live={false}>
              Add a camera node to capture snapshots. No placeholder image is shown.
            </StateNotice>
          </article>
        )}
        <article className="ngds-panel gallery-panel">
          <h3 className="ngds-panel__title">{garden.emptySystemName}</h3>
          <MeasurementBoard label={`${garden.emptySystemName} measurements`} measurements={[]} />
        </article>
        <article className="ngds-panel gallery-panel">
          <h3 className="ngds-panel__title">Board read failed</h3>
          <StateNotice kind="error" title="Could not load measurements" live={false}
            action={<Button onClick={() => setRetry("Retry pressed: gallery only, no request was sent.")}>Retry</Button>}>
            {retry}
          </StateNotice>
        </article>
        <article className="ngds-panel gallery-panel">
          <h3 className="ngds-panel__title">Board loading</h3>
          <StateNotice kind="loading" title="Loading measurements…" live={false}>Previous context is not shown as new data.</StateNotice>
        </article>
      </div>
    </section>
  );
}

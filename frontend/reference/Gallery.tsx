import { Brand } from "../src/design-system/layout/Brand";
import { useEffect, useMemo, useState } from "react";
import {
  Checkbox,
  DesignSystemRoot,
  DS_THEME_NAMES,
  SelectField,
} from "../src/design-system";
import { GARDENS, SCENARIOS, buildGarden } from "./fixtures/gardens";
import { readGalleryState, SECTIONS, writeGalleryState, type GalleryState } from "./galleryState";
import { FoundationsSection } from "./sections/Foundations";
import { PrimitivesSection } from "./sections/Primitives";
import { InstrumentsSection, ObjectsSection, StatesSection } from "./sections/Product";
import "./gallery.css";

/**
 * P1 reference gallery. Renders the real v2 React components with the
 * deterministic fixture adapter. No hub connection, no device command,
 * no configuration write; every simulated outcome says so.
 */
export function Gallery() {
  const [state, setState] = useState<GalleryState>(() => readGalleryState(window.location.search));
  const garden = useMemo(
    () => buildGarden(state.garden, state.scenario, state.camera),
    [state.garden, state.scenario, state.camera],
  );

  useEffect(() => {
    window.history.replaceState(null, "", `${window.location.pathname}${writeGalleryState(state)}`);
  }, [state]);

  function set<K extends keyof GalleryState>(key: K, value: GalleryState[K]) {
    setState((previous) => ({ ...previous, [key]: value }));
  }

  const show = (id: GalleryState["section"]) => state.section === "all" || state.section === id;

  return (
    <DesignSystemRoot theme={state.theme} forceReducedMotion={state.reduceMotion} className="gallery">
      <header className="gallery__header">
        <div className="ngds-brand">
          <Brand />
        </div>
        <p className="gallery__fixture-banner" role="note">
          Reference gallery · fixture data only · no hub connection, device commands or configuration writes
        </p>
      </header>

      <main className="gallery__main" id="main">
        <div className="gallery__intro">
          <span className="ngds-eyebrow">P1 · A5 React foundation · Design System v2 rc.2</span>
          <h1 className="gallery__title">Component gallery</h1>
          <p className="ngds-helper">
            Botanical Precision · {DS_THEME_NAMES.light} and {DS_THEME_NAMES.dark}. The components here are the
            reusable React implementation; the data is a deterministic fixture adapter.
          </p>
        </div>

        <section className="gallery__controls" aria-label="Gallery controls">
          <SelectField label="Theme" value={state.theme} onChange={(e) => set("theme", e.target.value as GalleryState["theme"])}
            options={[{ value: "light", label: DS_THEME_NAMES.light }, { value: "dark", label: DS_THEME_NAMES.dark }]} />
          <SelectField label="Garden" value={state.garden} onChange={(e) => set("garden", e.target.value as GalleryState["garden"])}
            options={GARDENS.map((g) => ({ value: g.id, label: g.label }))} />
          <SelectField label="Scenario" value={state.scenario} onChange={(e) => set("scenario", e.target.value as GalleryState["scenario"])}
            options={SCENARIOS.map((s) => ({ value: s.id, label: s.label }))} />
          <SelectField label="Board density" value={state.density} onChange={(e) => set("density", e.target.value as GalleryState["density"])}
            options={[{ value: "auto", label: "Auto" }, { value: "standard", label: "Standard" }, { value: "compact", label: "Compact" }]} />
          <SelectField label="Treatment (review tool)" value={state.treatment} onChange={(e) => set("treatment", e.target.value as GalleryState["treatment"])}
            options={[
              { value: "auto", label: "Auto (by density)" },
              { value: "instrument", label: "Instrument · side-by-side" },
              { value: "trend", label: "Trend · full-width history" },
              { value: "context", label: "Context · specific instrument" },
            ]} />
          <SelectField label="Camera" value={state.camera} onChange={(e) => set("camera", e.target.value as GalleryState["camera"])}
            options={[
              { value: "scenario", label: "Follow scenario" },
              { value: "waiting", label: "Waiting for first snapshot" },
              { value: "unavailable", label: "Capture unavailable" },
              { value: "stored", label: "Stored snapshot (fixture)" },
            ]} />
          <SelectField label="Section" value={state.section} onChange={(e) => set("section", e.target.value as GalleryState["section"])}
            options={SECTIONS.map((s) => ({ value: s.id, label: s.label }))} />
          <div className="gallery__control-check">
            <Checkbox label="Simulate reduced motion" checked={state.reduceMotion} onChange={(e) => set("reduceMotion", e.target.checked)} />
          </div>
        </section>

        {show("foundations") && <FoundationsSection theme={state.theme} />}
        {show("primitives") && <PrimitivesSection />}
        {show("instruments") && <InstrumentsSection garden={garden} density={state.density} treatment={state.treatment} />}
        {show("objects") && <ObjectsSection garden={garden} />}
        {show("states") && <StatesSection garden={garden} />}

        <footer className="gallery__footer ngds-helper">
          Schematic art is a placeholder, not a final asset. Browser checks of this gallery are not WCAG or hardware
          qualification.
        </footer>
      </main>
    </DesignSystemRoot>
  );
}

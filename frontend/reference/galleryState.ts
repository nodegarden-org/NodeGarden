import type { DensityPreference, DsTheme, TreatmentPreference } from "../src/design-system";
import { GARDENS, SCENARIOS, type CameraOverride, type GardenId, type ScenarioId } from "./fixtures/gardens";

export const SECTIONS = [
  { id: "all", label: "All sections" },
  { id: "foundations", label: "Foundations" },
  { id: "primitives", label: "Shared primitives" },
  { id: "instruments", label: "Living Instruments" },
  { id: "objects", label: "Objects, anchor and facts" },
  { id: "states", label: "Camera and content states" },
] as const;
export type SectionId = (typeof SECTIONS)[number]["id"];

export type GalleryState = {
  theme: DsTheme;
  garden: GardenId;
  scenario: ScenarioId;
  density: DensityPreference;
  treatment: TreatmentPreference;
  camera: CameraOverride;
  reduceMotion: boolean;
  section: SectionId;
};

const DEFAULTS: GalleryState = {
  theme: "light",
  garden: "terrace",
  scenario: "attention",
  density: "auto",
  treatment: "auto",
  camera: "scenario",
  reduceMotion: false,
  section: "all",
};

function pick<T extends string>(value: string | null, allowed: readonly T[], fallback: T): T {
  return value !== null && (allowed as readonly string[]).includes(value) ? (value as T) : fallback;
}

/** Gallery state lives in the URL so every view is a reproducible link. */
export function readGalleryState(search: string): GalleryState {
  const params = new URLSearchParams(search);
  return {
    theme: pick(params.get("theme"), ["light", "dark"], DEFAULTS.theme),
    garden: pick(params.get("garden"), GARDENS.map((g) => g.id), DEFAULTS.garden),
    scenario: pick(params.get("scenario"), SCENARIOS.map((s) => s.id), DEFAULTS.scenario),
    density: pick(params.get("density"), ["auto", "standard", "compact"], DEFAULTS.density),
    treatment: pick(params.get("treatment"), ["auto", "instrument", "trend", "context"], DEFAULTS.treatment),
    camera: pick(params.get("camera"), ["scenario", "waiting", "unavailable", "stored"], DEFAULTS.camera),
    reduceMotion: params.get("motion") === "reduce",
    section: pick(params.get("section"), SECTIONS.map((s) => s.id), DEFAULTS.section),
  };
}

export function writeGalleryState(state: GalleryState): string {
  const params = new URLSearchParams();
  (Object.keys(DEFAULTS) as Array<keyof GalleryState>).forEach((key) => {
    if (key === "reduceMotion") {
      if (state.reduceMotion) params.set("motion", "reduce");
      return;
    }
    if (state[key] !== DEFAULTS[key]) params.set(key, String(state[key]));
  });
  const query = params.toString();
  return query ? `?${query}` : "";
}

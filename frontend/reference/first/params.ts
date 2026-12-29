import { WORLD_SCENARIOS, type WorldScenarioId } from "../daily/world";
import { APPLY_SCENARIOS } from "./fixtures/apply";
import { BOOTSTRAP_SCENARIOS } from "./fixtures/bootstrap";
import { CAMERA_SCENARIOS } from "./fixtures/camera";
import { HARDWARE_SCENARIOS } from "./fixtures/discovery";
import { INSTALLATION_SCENARIOS, type InstallationScenarioId } from "./fixtures/installation";

/** Reference parameters of the first journey (URL search; reference tooling, not product state). */
export type FirstParams = {
  context: "install" | "demo";
  demoScenario: WorldScenarioId;
  bootstrap: string;
  hardware: string;
  apply: string;
  installation: InstallationScenarioId;
  /** Camera runtime and live-relay fixture (P3-OE6). */
  camera: string;
  /** auto: the fixture hub answers on its own; step: only on "Next hub response". */
  pace: "auto" | "step";
};

export function readFirstParams(): FirstParams {
  const p = new URLSearchParams(window.location.search);
  const pick = <T extends string>(key: string, allowed: readonly T[], fallback: T): T => (allowed.includes(p.get(key) as T) ? (p.get(key) as T) : fallback);
  return {
    context: p.get("ctx") === "demo" ? "demo" : "install",
    demoScenario: pick("demo", WORLD_SCENARIOS.map((s) => s.id), "normal"),
    bootstrap: pick("boot", BOOTSTRAP_SCENARIOS.map((s) => s.id), "first_boot"),
    hardware: pick("hw", HARDWARE_SCENARIOS.map((s) => s.id), "hub_usb"),
    apply: pick("apply", APPLY_SCENARIOS.map((s) => s.id), "immediate"),
    installation: pick("inst", INSTALLATION_SCENARIOS.map((s) => s.id), "first_run"),
    camera: pick("cam", CAMERA_SCENARIOS.map((s) => s.id), "ready"),
    pace: p.get("pace") === "step" ? "step" : "auto",
  };
}

export function writeFirstParams(f: FirstParams) {
  const p = new URLSearchParams(window.location.search);
  const set = (key: string, value: string | null) => (value === null ? p.delete(key) : p.set(key, value));
  set("ctx", f.context === "demo" ? "demo" : null);
  set("demo", f.context === "demo" && f.demoScenario !== "normal" ? f.demoScenario : null);
  set("boot", f.bootstrap !== "first_boot" ? f.bootstrap : null);
  set("hw", f.hardware !== "hub_usb" ? f.hardware : null);
  set("apply", f.apply !== "immediate" ? f.apply : null);
  set("inst", f.installation !== "first_run" ? f.installation : null);
  set("cam", f.camera !== "ready" ? f.camera : null);
  set("pace", f.pace === "step" ? "step" : null);
  window.history.replaceState(window.history.state, "", `${window.location.pathname}?${p}${window.location.hash}`);
}

/** Step mode: one signal advances the bootstrap status sequence. */
export const NEXT_EVENT = "ngref:next-response";


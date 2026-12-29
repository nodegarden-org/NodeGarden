import { createContext, useContext } from "react";
import type { NodeSnapshot } from "../../../api/nodeDetail";
import type { PlannerError, WiringPlan } from "../../../api/wiringPlan";
import type { DiscoveryEvidence, Resolution, SensorCatalog } from "./sensorCatalog";
import type { WiringCatalog, WiringReview } from "./wiringCatalog";

export type Catalog = { sensors: SensorCatalog; wiring: WiringCatalog };
export const SensorContext = createContext<Catalog | null>(null);
export function useSensors() { return useContext(SensorContext)!.sensors; }
export function useWiring() { return useContext(SensorContext)!.wiring; }

export type SetupStep = "identify" | "measure" | "camera" | "wiring" | "review";
export const SetupStepsContext = createContext<{
  camera: boolean;
  href: (step: SetupStep | "discover") => string;
} | null>(null);

export type Step = "measure" | "wiring" | "review" | "apply";
export const StepsContext = createContext<((step:Step)=>void) | null>(null);
export function useSteps() { return useContext(StepsContext); }

export type Draft = {
  nodeId: string;
  name: string;
  node: NodeSnapshot;
  evidence: DiscoveryEvidence;
  edit: WiringPlan | null;
  resolution: Resolution;
  intervals: Record<string, number>;
  plan: WiringPlan | null;
  changedFrom: WiringPlan | null;
  review: WiringReview | null;
};

export type WizardProps = {
  draft: Draft;
  setDraft: (draft: Draft) => void;
  onMeasureFocus?: string;
  onMeasure: (key?:string) => void;
  onBoard: () => void;
  onPrepare: () => void;
  onPlan: (draft:Draft) => void;
  onReview: (draft:Draft) => void;
  onWiring: () => void;
  busy: boolean;
  live: boolean;
  unchanged: boolean;
  submit: () => void;
  refusal: PlannerError[] | null;
};

export type SelectionProps = Omit<WizardProps, "submit" | "unchanged" | "onWiring">;

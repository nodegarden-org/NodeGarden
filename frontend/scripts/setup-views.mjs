// A single Vite import keeps the screens and their React context in one graph.
export { SensorContext, SetupStepsContext } from "../src/features/onboarding/hardware/context";
export { WiringScreen, StoredWiring } from "../src/features/onboarding/hardware/Wiring";
export { ReviewScreen } from "../src/features/onboarding/hardware/Review";
export { IdentifyStep } from "../src/features/onboarding/steps/IdentifyStep";
export { boardProfileKeys } from "../src/hooks/useBoardProfiles";

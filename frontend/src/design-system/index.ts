/**
 * NodeGarden Design System v2 — public surface (A5 / P1 foundation, P2 daily experience,
 * P3 first experience).
 *
 * Not imported by any production route. Production adoption happens in
 * approved A6 slices (see ./README.md).
 */
export { DesignSystemRoot } from "./DesignSystemRoot";
export { useDsEnvironment, type DsEnvironment } from "./context";
export {
  DS_CONTAINER_BREAKPOINTS,
  DS_THEMES,
  DS_THEME_NAMES,
  type DsTheme,
} from "./foundations";

export { Button, ButtonLink, IconButton } from "./primitives/Button";
export { buttonClass, type ButtonVariant } from "./primitives/buttonClass";
export {
  NumberField,
  SelectField,
  TextAreaField,
  TextField,
  type SelectOption,
} from "./primitives/Field";
export {
  Checkbox,
  RadioGroup,
  SelectionCardGroup,
  SwitchField,
  type ChoiceOption,
} from "./primitives/Choice";
export { Tabs, type TabItem } from "./primitives/Tabs";
export { ContextHelp, Disclosure } from "./primitives/Disclosure";
export { ConfirmDialog, Dialog } from "./primitives/Dialog";
export { StateNotice, type ContentStateKind } from "./primitives/StateNotice";

export { AssessmentIcon, AssessmentLine, AssessmentStatus } from "./product/Assessment";
export { HistoryChart } from "./product/HistoryChart";
export { HumidityInstrument, RangeInstrument, Sparkline } from "./product/Instruments";
export { FILTER_ABOVE, MeasurementBoard, type BoardGroup, type BoardView } from "./product/MeasurementBoard";
export { CompareChart } from "./product/CompareChart";
export {
  CIRCUIT_MS,
  circuitReducer,
  initialCircuit,
  useLivingCircuit,
  type CircuitAction,
  type CircuitState,
} from "./product/livingCircuit";
export { MeasurementCard, type CardPresentationDensity } from "./product/MeasurementCard";
export { CameraCard, ObjectCard, TechnicalFacts, VisualAnchor } from "./product/ObjectViews";
export { HardwareCard, type HardwareCardLayout, type HardwareCardPresentation } from "./product/HardwareCard";
export {
  HardwareStatusAnchor,
  HardwareStatusSymbolMark,
  type HardwareStatus,
  type HardwareStatusSymbol,
  type HardwareStatusTone,
} from "./product/HardwareStatus";
export { SchematicArt, type CircuitSignal, type GrowthPose } from "./product/SchematicArt";
export {
  GROWTH_CATCHUP_STEP_MS,
  GrowthAnchor,
  SemanticConnection,
  WizardSteps,
  type GrowthStage,
  type WireEnd,
  type WireRole,
  type WizardStep,
} from "./product/Setup";
export { AppShell, Breadcrumbs, SpatialLayout, UtilityCapsule, type CapsuleMode, type DockItem } from "./layout/AppShell";
export { AttentionPanel } from "./layout/AttentionPanel";
export { ArrivalOverlay, ARRIVAL_DISMISS_MS, ARRIVAL_FADE_MS, ARRIVAL_HOLD_MS, ARRIVAL_REDUCED_HOLD_MS } from "./layout/ArrivalOverlay";
export { LivingWelcome, WELCOME_ENTRANCE_MS } from "./layout/LivingWelcome";
export { useShowcase, type ShowcaseControl } from "./layout/useShowcase";
export { SWIPE_MIN_PX, useSwipe } from "./layout/useSwipe";
export {
  ASSESSMENT_COLOR,
  ASSESSMENT_LABEL,
  AUTO_COMPACT_ABOVE,
  QUANTITY_LABEL,
  QUANTITY_OF,
  SHOWCASE_DWELL_MS,
  WELCOME_HEADLINE,
  assessmentStyle,
  axisDomain,
  axisLabel,
  compareLayout,
  hasNumericHistory,
  disjointWindows,
  encodingFor,
  historyStats,
  resolveDensity,
  resolveTreatment,
  sameQuantity,
  showcaseOrder,
  timeDomain,
  type CompareLayout,
  type CardDensity,
  type DensityPreference,
  type Encoding,
  type Treatment,
  type TreatmentPreference,
} from "./product/presentation";
export {
  welcomeActionLabel,
  welcomeExplanation,
  type WelcomeLanguageInput,
  type WelcomeReason,
} from "./product/language";
export type * from "./product/types";

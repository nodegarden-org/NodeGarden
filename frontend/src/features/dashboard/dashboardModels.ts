import type {
  ConnectivityCounts,
  GardenCompletenessAxis,
  GardenHealthGarden,
  GardenHealthPrimaryReason,
  GardenHealthResponse,
} from "../../api/gardenHealth";
import type { GardenListItem } from "../../api/types";
import { isLiving, presentLiving } from "../../lib/livingAssessment";

export type OverviewGardenState =
  | "steady"
  | "warning"
  | "critical"
  | "readings-unavailable"
  | "waiting"
  | "dormant";

export type OverviewStewardState =
  | OverviewGardenState
  | "welcome";

export type OverviewGardenModel = {
  gardenId: string;
  name: string;
  displayOrder: number;
  createdAt: string;
  state: OverviewGardenState;
  pill: string;
  healthReason: string | null;
  completenessReason: string | null;
  historical: boolean;
  noContact: boolean;
  readingsWithoutLimits: boolean;
  alerts: string | null;
  waitingNodeName: string | null;
  provisionedNodeCount: number;
  lastContactAt: string | null;
};

export type OverviewStewardModel = {
  state: OverviewStewardState;
  headline: string;
  pill: string | null;
  supportingCopy: string;
};

export type OverviewPageStage =
  | "nothing_yet"
  | "dormant_gardens"
  | "waiting_for_first_reading"
  | "populated";

export type OverviewPageModel = {
  stage: OverviewPageStage;
  steward: OverviewStewardModel;
  gardens: OverviewGardenModel[];
};

export function createOverviewPageModel(
  response: GardenHealthResponse,
  gardenStructures?: GardenListItem[],
  current = true,
): OverviewPageModel {
  const nodeCounts = new Map(
    gardenStructures?.map((garden) => [garden.garden_id, garden.node_count]),
  );
  const gardens = response.gardens
    .map((garden) => createGardenModel(garden, nodeCounts.get(garden.garden_id), current))
    .sort(compareGardenOrder);

  const assessment = presentLiving(response.living, current);
  if (current && (gardenStructures?.length ?? gardens.length) === 0 && gardens.length === 0) {
    return {
      stage: "nothing_yet",
      steward: {
        state: "welcome",
        headline: "Welcome to NodeGarden",
        pill: null,
        supportingCopy: "This is where your garden will grow — let's plant the first node together.",
      },
      gardens,
    };
  }

  if (current && gardens.length > 0 && gardens.every((garden) => garden.state === "dormant")) {
    return {
      stage: "dormant_gardens",
      steward: {
        state: "dormant",
        headline: "One step to go",
        pill: null,
        supportingCopy: "Your garden is ready — add a node and it comes alive.",
      },
      gardens,
    };
  }

  if (current && response.living?.reason === "waiting" && isWaitingForFirstReading(response.completeness)) {
    return {
      stage: "waiting_for_first_reading",
      steward: {
        state: "waiting",
        headline: "Almost there",
        pill: assessment.label,
        supportingCopy: provisionedNodeTotal(gardens) > 1
          ? "Your nodes are set up — waiting for their first readings."
          : "Your node is set up — waiting for its first reading.",
      },
      gardens,
    };
  }

  return {
    stage: "populated",
    steward: {
      state: overviewState[assessment.state],
      headline: !current ? "Current assessment unavailable" : "Garden monitoring",
      pill: assessment.label,
      supportingCopy: [assessment.reason, assessment.dataGap, assessment.alerts].filter(Boolean).join(" · "),
    },
    gardens,
  };
}

// Keep the established layout classes, including setup and first-run states.
const overviewState = {
  ok: "steady",
  attention: "warning",
  critical: "critical",
  not_assessed: "readings-unavailable",
} as const;

function createGardenModel(
  garden: GardenHealthGarden,
  provisionedNodeCount: number | undefined,
  current: boolean,
): OverviewGardenModel {
  const presentation = presentLiving(garden.living, current);
  const count = provisionedNodeCount ?? connectivityTotal(garden.completeness.connectivity_counts);
  const state = current && count === 0 && presentation.state === "not_assessed" ? "dormant"
    : current && garden.living?.reason === "waiting" && isWaitingForFirstReading(garden.completeness)
      ? "waiting" : overviewState[presentation.state];
  return {
    gardenId: garden.garden_id,
    name: garden.name,
    displayOrder: garden.display_order,
    createdAt: garden.created_at,
    state,
    pill: presentation.label,
    healthReason: presentation.reason,
    completenessReason: presentation.dataGap,
    historical: presentation.historical,
    alerts: presentation.alerts,
    noContact: current && garden.completeness.primary_reason?.type === "garden_no_contact",
    // Only the Hub's current, sourced no_limits verdict can support this copy.
    readingsWithoutLimits: current && isLiving(garden.living)
      && garden.living.status === "neutral" && garden.living.reason === "no_limits"
      && !!garden.living.node_id && !!garden.living.measurement_id
      && garden.living.data_gap === null && garden.living.open_alert_count === 0
      && garden.completeness.connectivity_counts.online > 0
      && garden.completeness.measurement_state_counts.ok > 0,
    waitingNodeName: state === "waiting"
      ? garden.completeness.primary_reason?.node_name ?? null
      : null,
    provisionedNodeCount: count,
    lastContactAt: garden.last_contact_at,
  };
}

export function completenessCopy(
  reason: GardenHealthPrimaryReason | null,
): string {
  if (!reason) return "NodeGarden can't confirm every expected reading.";
  const measurement = reason.measurement_id ?? "An expected reading";
  const node = reason.node_name ?? "A node";
  switch (reason.type) {
    case "system_no_contact":
      return reason.message;
    case "garden_no_contact":
      return "No node is checking in.";
    case "offline_node":
      return `${node} is offline.`;
    case "measurement_failed":
      return `${measurement} failed.`;
    case "measurement_never_reported":
      return `${measurement} has never reported.`;
    case "measurement_stale":
      return `${measurement} is stale.`;
    case "node_stale":
      return `${node} is checking in late (stale).`;
    case "measurement_unknown":
      return `NodeGarden can't determine the current state of ${measurement}.`;
    case "node_unknown":
      return `NodeGarden can't determine whether ${node} is checking in.`;
    case "unknown":
      return reason.message;
    default:
      if (reason.state === "failed") return `${measurement} failed.`;
      if (reason.state === "stale") return `${measurement} is stale.`;
      if (reason.state === "unknown") return reason.message;
      return reason.message;
  }
}

export function isWaitingForFirstReading(
  completeness: GardenCompletenessAxis,
): boolean {
  return completeness.connectivity_counts.online > 0
    && completeness.expected_measurement_count > 0
    && !completeness.has_assessable_measurements
    && completeness.assessable_measurement_count === 0
    && completeness.never_reported_count
      === completeness.expected_measurement_count
    && completeness.unknown_node_coverage_count === 0
    && completeness.measurement_state_counts.failed === 0
    && completeness.measurement_state_counts.unknown === 0
    && completeness.primary_reason?.type === "measurement_never_reported";
}

export function hasReportedExpectedMeasurement(
  completeness: GardenCompletenessAxis,
): boolean {
  return completeness.expected_measurement_count > 0
    && completeness.never_reported_count
      < completeness.expected_measurement_count;
}

function connectivityTotal(counts: ConnectivityCounts): number {
  return counts.online + counts.stale + counts.offline + counts.unknown;
}

function provisionedNodeTotal(gardens: OverviewGardenModel[]): number {
  return gardens.reduce(
    (total, garden) => total + garden.provisionedNodeCount,
    0,
  );
}

function compareGardenOrder(
  left: OverviewGardenModel,
  right: OverviewGardenModel,
): number {
  return left.displayOrder - right.displayOrder
    || timestamp(left.createdAt) - timestamp(right.createdAt)
    || left.gardenId.localeCompare(right.gardenId);
}

function timestamp(value: string): number {
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? 0 : parsed;
}

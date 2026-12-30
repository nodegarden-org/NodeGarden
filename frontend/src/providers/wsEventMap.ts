import { settingsKeys } from "../hooks/useSettings";
/**
 * WebSocket Event → React Query Invalidation Map
 *
 * Maps each WebSocket event name to the query keys that should
 * be invalidated when that event arrives. Events with `debounceMs`
 * are coalesced before invalidation.
 *
 * To add a new event: add one entry here. No provider code changes.
 */

import { nodeKeys } from "../hooks/useNodes";
import { gardenKeys } from "../hooks/useGardens";
import { sensorKeys } from "../hooks/useSensorData";
import { alertKeys, ruleChangeKeys } from "../hooks/useAlerts";
import { gardenHealthKeys } from "../hooks/useGardenHealth";
import { cameraKeys } from "../hooks/useCamera";
import { commandKeys } from "../hooks/useCommands";
import { firmwareKeys } from "../hooks/useFirmware";
import { configStateKeys } from "../hooks/useAnalogScaling";
import { WS_SENSOR_DEBOUNCE_MS } from "../lib/constants";
import { nodeDetailKeys } from "../hooks/nodeDetailKeys";
import { journalKeys } from "../hooks/useJournal";
import { fleetKeys } from "../hooks/fleetKeys";

export type InvalidationRule = {
  /** Query keys to invalidate. */
  queryKeys: readonly (readonly unknown[])[];
  /** If set, coalesce invalidations within this window. */
  debounceMs?: number;
};

type EventPayload = Record<string, unknown>;

export type GardenCreatedEvent = { garden_id: string };
export type GardenUpdatedEvent = {
  garden_id: string;
  updated_fields: ("name" | "description" | "image_id")[];
};
export type GardenRemovedEvent = { garden_id: string };
export type SystemCreatedEvent = { garden_id: string; system_id: string };
export type SystemUpdatedEvent = {
  garden_id: string;
  system_id: string;
  updated_fields: ("name" | "image_id")[];
};
export type SystemRemovedEvent = { garden_id: string; system_id: string };
export type NodeUpdatedEvent = {
  node_id: string;
  name: string | null;
  garden_id: string | null;
  garden_name: string | null;
  system_id: string | null;
  system_name: string | null;
  updated_fields: ("name" | "garden_id" | "system_id")[];
  updated_at: string;
};
export type AlertRuleMutationEvent = {
  alert_rule_id: string;
  scope_type: "global" | "garden" | "system" | "node";
  scope_id: string | null;
};
export type FirmwareArtifactChangedEvent = {
  version: string;
  build_hash: string;
};
export type OtaOperationChangedEvent = {
  node_id: string;
  operation_id: string;
  event: string;
  source: string;
  from_state: string | null;
  state: string;
  state_class: string;
  installation_outcome: string;
  recorded_at: string;
};

export type PassBWebSocketEventPayloads = {
  garden_created: GardenCreatedEvent;
  garden_updated: GardenUpdatedEvent;
  garden_removed: GardenRemovedEvent;
  system_created: SystemCreatedEvent;
  system_updated: SystemUpdatedEvent;
  system_removed: SystemRemovedEvent;
  node_updated: NodeUpdatedEvent;
  alert_rule_created: AlertRuleMutationEvent;
  alert_rule_updated: AlertRuleMutationEvent;
  alert_rule_removed: AlertRuleMutationEvent;
};

function imageOnly({ updated_fields }: GardenUpdatedEvent | SystemUpdatedEvent) {
  return Array.isArray(updated_fields) && updated_fields.length === 1 && updated_fields[0] === "image_id";
}

function typedEvent<P extends EventPayload>(
  factory: (payload: P) => InvalidationRule,
): (payload: EventPayload) => InvalidationRule {
  return (payload) => factory(payload as P);
}

/**
 * A Journal item keeps its historical snapshot name for ever, but it also
 * reports what that garden/system/node is called *today* and whether it still
 * exists. Topology renames and removals therefore restate Journal read models
 * and their filter labels, without ever rewriting the snapshot.
 */
const JOURNAL_CONTEXT_KEYS = [
  journalKeys.lists(),
  journalKeys.filterOptions(),
  journalKeys.details(),
] as const;

/**
 * Each key is a WebSocket event name (from the `event` field).
 * The function receives the event payload and returns which
 * queries to invalidate.
 */
export const WS_EVENT_MAP: Record<
  string,
  (payload: EventPayload) => InvalidationRule
> = {
  // --- gardens channel ---

  garden_created: typedEvent<GardenCreatedEvent>(() => ({
    queryKeys: [
      gardenKeys.lists(),
      alertKeys.attention(),
      gardenHealthKeys.detail(),
      alertKeys.rules(),
      alertKeys.impactPreviews(),
    ],
  })),

  garden_updated: typedEvent<GardenUpdatedEvent>((p) => {
    if (imageOnly(p)) return { queryKeys: [gardenKeys.lists(), gardenKeys.detail(p.garden_id)] };
    const topology = [
      gardenKeys.lists(),
      gardenKeys.detail(p.garden_id),
      fleetKeys.lists(),
    ] as const;
    if (!Array.isArray(p.updated_fields) || !p.updated_fields.includes("name")) {
      return { queryKeys: topology };
    }
    return {
      queryKeys: [
        ...topology,
        alertKeys.attention(),
        gardenHealthKeys.detail(),
        nodeKeys.lists(),
        alertKeys.rules(),
        ...JOURNAL_CONTEXT_KEYS,
      ],
    };
  }),

  garden_removed: typedEvent<GardenRemovedEvent>((p) => ({
    queryKeys: [
      gardenKeys.lists(),
      gardenKeys.detail(p.garden_id),
      alertKeys.attention(),
      gardenHealthKeys.detail(),
      nodeKeys.lists(),
      alertKeys.rules(),
      alertKeys.impactPreviews(),
      ...JOURNAL_CONTEXT_KEYS,
    ],
  })),

  system_created: typedEvent<SystemCreatedEvent>((p) => ({
    queryKeys: [
      gardenKeys.lists(),
      gardenKeys.detail(p.garden_id),
      alertKeys.attention(),
      gardenHealthKeys.detail(),
      alertKeys.impactPreviews(),
    ],
  })),

  system_updated: typedEvent<SystemUpdatedEvent>((p) => ({
    queryKeys: imageOnly(p) ? [gardenKeys.lists(), gardenKeys.detail(p.garden_id)] : [
      gardenKeys.lists(),
      gardenKeys.detail(p.garden_id),
      alertKeys.attention(),
      gardenHealthKeys.detail(),
      nodeKeys.lists(),
      alertKeys.rules(),
      ...JOURNAL_CONTEXT_KEYS,
      fleetKeys.lists(),
    ],
  })),

  system_removed: typedEvent<SystemRemovedEvent>((p) => ({
    queryKeys: [
      nodeDetailKeys.root,
      gardenKeys.lists(),
      gardenKeys.detail(p.garden_id),
      alertKeys.attention(),
      gardenHealthKeys.detail(),
      nodeKeys.lists(),
      alertKeys.rules(),
      alertKeys.impactPreviews(),
      ...JOURNAL_CONTEXT_KEYS,
      fleetKeys.lists(),
    ],
  })),

  // --- nodes channel ---

  node_discovered: () => ({
    queryKeys: [nodeKeys.lists(), nodeKeys.discovered(), fleetKeys.lists()],
  }),

  node_provisioned: (p) => ({
    queryKeys: [
      nodeKeys.lists(),
      nodeKeys.discovered(),
      nodeKeys.detail(p.node_id as string),
      gardenKeys.lists(),
      ...currentGardenDetailKey(p),
      alertKeys.attention(),
      gardenHealthKeys.detail(),
      ...JOURNAL_CONTEXT_KEYS,
      // Provisioning changes which nodes the reaching filter sees.
      alertKeys.rules(),
      alertKeys.impactPreviews(),
      fleetKeys.lists(),
    ],
  }),

  node_updated: (p) => ({
    queryKeys: [
      nodeKeys.lists(),
      nodeKeys.detail(p.node_id as string),
      gardenKeys.all,
      alertKeys.attention(),
      gardenHealthKeys.detail(),
      // A rename restates `scope_name` on node-scoped rules; an assignment
      // change restates reaching membership. The local patch hook already
      // invalidates R — the echo must reconcile other tabs identically.
      alertKeys.rules(),
      alertKeys.impactPreviews(),
      ...JOURNAL_CONTEXT_KEYS,
      fleetKeys.lists(),
    ],
  }),

  node_connectivity_changed: (p) => ({
    queryKeys: [
      nodeKeys.lists(),
      nodeKeys.detail(p.node_id as string),
      nodeDetailKeys.assessment(p.node_id as string),
      gardenKeys.all,
      alertKeys.attention(),
      gardenHealthKeys.detail(),
      fleetKeys.lists(),
    ],
    debounceMs: WS_SENSOR_DEBOUNCE_MS,
  }),

  node_removed: (p) => ({
    queryKeys: [
      settingsKeys.mediaStorage(),
      nodeKeys.lists(),
      gardenKeys.lists(),
      ...currentGardenDetailKey(p),
      alertKeys.attention(),
      gardenHealthKeys.detail(),
      // Node-scoped rules of the removed node lose their resolvable scope.
      alertKeys.rules(),
      alertKeys.impactPreviews(),
      ...JOURNAL_CONTEXT_KEYS,
      // Removal can close an ongoing episode.
      journalKeys.state(),
      fleetKeys.lists(),
    ],
  }),

  node_runtime_changed: (p) => ({
    queryKeys: [
      gardenHealthKeys.detail(),
      nodeKeys.detail(p.node_id as string),
      nodeDetailKeys.assessment(p.node_id as string),
      fleetKeys.lists(),
    ],
    debounceMs: WS_SENSOR_DEBOUNCE_MS,
  }),

  // --- alerts channel ---

  // Cooldown evidence changes the assessment without creating an episode.
  threshold_evidence_changed: (p) => ({
    queryKeys: [
      nodeDetailKeys.inventory(p.node_id as string),
      nodeDetailKeys.assessment(p.node_id as string),
      alertKeys.attention(),
      gardenHealthKeys.detail(),
    ],
    debounceMs: WS_SENSOR_DEBOUNCE_MS,
  }),

  alert_triggered: (p) => ({
    queryKeys: [
      alertKeys.events(),
      nodeDetailKeys.inventory(p.node_id as string),
      nodeDetailKeys.assessment(p.node_id as string),
      gardenHealthKeys.detail(),
      ...JOURNAL_CONTEXT_KEYS,
      // A first Episode is Journal history: it ends the first-run state.
      journalKeys.state(),
    ],
  }),

  // A repeated violation updates retained evidence without a new episode.
  alert_retriggered: (p) => ({
    queryKeys: [
      alertKeys.events(),
      nodeDetailKeys.inventory(p.node_id as string),
      nodeDetailKeys.assessment(p.node_id as string),
      gardenHealthKeys.detail(),
      journalKeys.lists(),
    ],
    debounceMs: WS_SENSOR_DEBOUNCE_MS,
  }),

  alert_resolved: (p) => ({
    queryKeys: [
      alertKeys.events(),
      nodeDetailKeys.inventory(p.node_id as string),
      nodeDetailKeys.assessment(p.node_id as string),
      gardenHealthKeys.detail(),
      ...JOURNAL_CONTEXT_KEYS,
      // A first Episode is Journal history: it ends the first-run state.
      journalKeys.state(),
    ],
  }),

  alert_rule_created: typedEvent<AlertRuleMutationEvent>(() => ({
    queryKeys: ruleChangeKeys,
  })),

  alert_rule_updated: typedEvent<AlertRuleMutationEvent>(() => ({
    queryKeys: ruleChangeKeys,
  })),

  alert_rule_removed: typedEvent<AlertRuleMutationEvent>(() => ({
    queryKeys: ruleChangeKeys,
  })),

  // --- data:{nodeId} channel ---

  sensor_reading: (p) => ({
    queryKeys: [
      nodeDetailKeys.inventory(p.node_id as string),
      nodeDetailKeys.assessment(p.node_id as string),
      sensorKeys.latestRoot(),
      // Invalidate this node's history charts so open graphs
      // pick up the new point. Scoped to the node — other
      // nodes' charts are untouched.
      sensorKeys.historyNode(p.node_id as string),
      nodeKeys.lists(),
      gardenHealthKeys.detail(),
    ],
    debounceMs: WS_SENSOR_DEBOUNCE_MS,
  }),

  sensor_error: (p) => ({
    queryKeys: [
      nodeDetailKeys.inventory(p.node_id as string),
      nodeDetailKeys.assessment(p.node_id as string),
      sensorKeys.latestRoot(),
      sensorKeys.historyNode(p.node_id as string),
      nodeKeys.lists(),
      gardenHealthKeys.detail(),
    ],
    debounceMs: WS_SENSOR_DEBOUNCE_MS,
  }),

  diagnostics_update: (p) => ({
    queryKeys: [
      nodeKeys.detail(p.node_id as string),
      nodeDetailKeys.assessment(p.node_id as string),
      nodeDetailKeys.diagnosticsHistoryRoot(p.node_id as string),
    ],
    debounceMs: WS_SENSOR_DEBOUNCE_MS,
  }),

  battery_update: (p) => ({
    queryKeys: [
      nodeKeys.detail(p.node_id as string),
      nodeDetailKeys.assessment(p.node_id as string),
      nodeDetailKeys.batteryHistoryRoot(p.node_id as string),
    ],
    debounceMs: WS_SENSOR_DEBOUNCE_MS,
  }),

  // --- commands:{nodeId} channel ---

  command_status_changed: (p) => ({
    queryKeys: [
      nodeKeys.detail(p.node_id as string),
      commandKeys.node(p.node_id as string),
      nodeDetailKeys.assessment(p.node_id as string),
      firmwareKeys.ota(),
      ...commandResourceKeys(p),
    ],
  }),

  config_sync_changed: (p) => ({
    queryKeys: [
      journalKeys.lists(),
      nodeKeys.detail(p.node_id as string),
      nodeDetailKeys.inventory(p.node_id as string),
      nodeDetailKeys.assessment(p.node_id as string),
      nodeKeys.lists(),
      configStateKeys.detail(p.node_id as string),
      nodeDetailKeys.configRevisions(p.node_id as string),
      alertKeys.attention(),
      gardenHealthKeys.detail(),
      alertKeys.impactPreviews(),
      fleetKeys.lists(),
    ],
    // The Hub mirrors this event to nodes while retaining the per-node
    // commands channel. Consumers subscribed to both must refetch once.
    debounceMs: WS_SENSOR_DEBOUNCE_MS,
  }),

  // An OTA operation was created or changed state. The payload names it; the
  // state shown is always the one refetched from GET /api/ota and the
  // operation detail, never the payload's. Sent on commands:{nodeId} and
  // mirrored on nodes, so a view subscribed to both refetches once.
  ota_operation_changed: typedEvent<OtaOperationChangedEvent>((p) => ({
    queryKeys: [
      firmwareKeys.ota(),
      ...(typeof p.operation_id === "string" ? [firmwareKeys.operation(p.operation_id)] : []),
      nodeDetailKeys.assessment(p.node_id),
      commandKeys.node(p.node_id),
      nodeKeys.detail(p.node_id),
    ],
    debounceMs: WS_SENSOR_DEBOUNCE_MS,
  })),

  firmware_artifact_changed: typedEvent<FirmwareArtifactChangedEvent>(() => ({
    queryKeys: [fleetKeys.lists(), firmwareKeys.all],
  })),

  // --- camera:{nodeId} channel ---
  //
  // Camera events name a resource; they never carry the new camera truth
  // themselves. Each one invalidates exactly the families it describes so the
  // REST read that follows stays the only source of the displayed state.

  snapshot_available: (p) => ({
    queryKeys: [
      cameraKeys.latest(p.node_id as string),
      cameraKeys.snapshots(p.node_id as string),
      cameraKeys.storage(p.node_id as string),
      settingsKeys.mediaStorage(),
    ],
  }),

  snapshot_fetch_failed: (p) => ({
    queryKeys: [
      cameraKeys.latest(p.node_id as string),
      cameraKeys.snapshots(p.node_id as string),
    ],
  }),

  timelapse_ready: (p) => ({
    queryKeys: [
      cameraKeys.timelapses(p.node_id as string),
      cameraKeys.storage(p.node_id as string),
      settingsKeys.mediaStorage(),
    ],
  }),

  /**
   * The node's camera changed state — it came up, or it stopped answering.
   *
   * Invalidates the node resources that CARRY that state, not a camera store of
   * its own: `camera_state` lives on the node snapshot and gates `camera_live`
   * in the assessment, so both must be re-read. The payload names the event; it
   * is never written into the UI as the new truth.
   */
  camera_state_changed: (p) => ({
    queryKeys: [
      nodeKeys.detail(p.node_id as string),
      nodeDetailKeys.assessment(p.node_id as string),
    ],
  }),

  // --- calibration:{nodeId} channel ---

  calibration_sample: (p) => ({
    queryKeys: [
      gardenHealthKeys.detail(),
      nodeDetailKeys.assessment(p.node_id as string),
      nodeDetailKeys.inventory(p.node_id as string),
      nodeDetailKeys.calibration(p.node_id as string),
      nodeDetailKeys.calibrationHistory(p.node_id as string),
    ],
    debounceMs: WS_SENSOR_DEBOUNCE_MS,
  }),

  calibration_stability: () => ({ queryKeys: [] }),

  calibration_timeout_warning: (p) => ({
    queryKeys: [nodeDetailKeys.calibration(p.node_id as string)],
  }),
};

function commandResourceKeys(payload: EventPayload): readonly (readonly unknown[])[] {
  const nodeId = payload.node_id as string;
  switch (payload.cmd_type) {
    case "config":
      return [configStateKeys.detail(nodeId), nodeDetailKeys.configRevisions(nodeId)];
    case "calibrate":
    case "calibrate_save":
    case "calibrate_abort":
      return [
        gardenHealthKeys.detail(),
        nodeKeys.detail(nodeId),
        nodeDetailKeys.inventory(nodeId),
        nodeDetailKeys.calibration(nodeId),
        nodeDetailKeys.calibrationHistory(nodeId),
      ];
    case "snapshot":
      return [cameraKeys.latest(nodeId), cameraKeys.snapshots(nodeId)];
    default:
      return [];
  }
}

function currentGardenDetailKey(payload: EventPayload): readonly (readonly unknown[])[] {
  return typeof payload.garden_id === "string" && payload.garden_id.length > 0
    ? [gardenKeys.detail(payload.garden_id)]
    : [];
}

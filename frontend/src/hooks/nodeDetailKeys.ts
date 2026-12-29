import type { NodeHistoryParams, TechnicalEventParams } from "../api/nodeDetail";

export const nodeDetailKeys = {
  root: ["nodes", "detail"] as const,
  node: (nodeId: string) => [...nodeDetailKeys.root, nodeId] as const,
  inventory: (nodeId: string) => [...nodeDetailKeys.node(nodeId), "inventory"] as const,
  assessment: (nodeId: string) => [...nodeDetailKeys.node(nodeId), "assessment"] as const,
  commands: (nodeId: string) => ["commands", nodeId] as const,
  events: (nodeId: string) => ["nodeEvents", nodeId] as const,
  eventsList: (nodeId: string, params: TechnicalEventParams) =>
    [...nodeDetailKeys.events(nodeId), params] as const,
  diagnosticsHistoryRoot: (nodeId: string) => ["nodeHistory", nodeId, "diagnostics"] as const,
  diagnosticsHistory: (nodeId: string, params: NodeHistoryParams) =>
    [...nodeDetailKeys.diagnosticsHistoryRoot(nodeId), params] as const,
  batteryHistoryRoot: (nodeId: string) => ["nodeHistory", nodeId, "battery"] as const,
  batteryHistory: (nodeId: string, params: NodeHistoryParams) =>
    [...nodeDetailKeys.batteryHistoryRoot(nodeId), params] as const,
  config: (nodeId: string) => ["nodeConfigState", nodeId] as const,
  configRevisions: (nodeId: string) => ["nodeConfigRevisions", nodeId] as const,
  configRevision: (nodeId: string, version: number | null) =>
    [...nodeDetailKeys.configRevisions(nodeId), version] as const,
  calibration: (nodeId: string) => ["calibration", "activeSession", nodeId] as const,
  calibrationHistory: (nodeId: string) => ["calibration", "history", nodeId] as const,
  calibrationRecord: (nodeId: string, calibrationId: string) =>
    [...nodeDetailKeys.calibrationHistory(nodeId), calibrationId] as const,
  camera: (nodeId: string) => ["camera", nodeId] as const,
  analogScaling: (nodeId: string) => ["analogScaling", nodeId] as const,
  currentReadings: (nodeId: string) => ["sensors", "latest", { nodeId }] as const,
  readingHistory: (nodeId: string) => ["sensors", "history", nodeId] as const,
};

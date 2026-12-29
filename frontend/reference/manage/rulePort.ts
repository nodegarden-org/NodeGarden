/** The reference Vite config binds the shared rule editor to this finite
 * transport. No production client, subscriptions or optimistic rule writes.
 * One browser tab loads a single recorded scenario. */
import { ApiClientError } from "../../src/api/client";
import type { AlertRule, RuleImpactPreviewRequest } from "../../src/api/types";
import { ruleMeasurements } from "./model/ruleMeasurements";
import fixture from "./fixtures/attention-hub.json";
import workshop from "./fixtures/workshop-seeds.json";

const seed = workshop.seeds.find(s => s.id === "household")!;
const gardens = seed.gardens.map(g => ({
  garden_id: g.id, name: g.name,
  systems: seed.systems.filter(s => s.gardenId === g.id).map(s => ({ system_id: s.id, name: s.name })),
}));
const provisioned = seed.nodes.filter(n => n.provisioning === "provisioned");
export const measurements = (scope: AlertRule["scope_type"], id: string | null) =>
  ruleMeasurements(provisioned, scope, id);
const nodes = provisioned.map(n => ({
  node_id: n.nodeId, garden_id: n.gardenId, system_id: n.systemId, name: n.name,
}));

export function useGardens() { return { data: { items: gardens } }; }
export function useNodes() { return { data: { items: nodes } }; }
export function useChannel() { /* snapshot */ }

const { initial, notifying, pair, all, impact } = fixture.rules;
let notify = false;
export function resetRuleReplay() { notify = false; }

export async function getAlertRules() {
  const mode = new URLSearchParams(window.location.search).get("attention");
  const result = mode === "critical" ? pair : ["paged", "partial", "cursor"].includes(mode ?? "") ? all : initial;
  return notify ? { items: [notifying.items[0], ...result.items.slice(1)] } : result;
}

function unavailable(): never {
  throw new ApiClientError({ kind: "service_unavailable", status: 503,
    message: "This fixture supports changing Notify on Cool reservoir only. No other rule changes are available." });
}

// Replay only the Hub-tested metadata edit. Never fabricate the side
// effects on open episodes that would follow a change of condition.
export async function patchAlertRule(id: string, edit: Partial<AlertRule>) {
  const original = initial.items[0];
  if (id !== original.alert_rule_id || typeof edit.notify !== "boolean" ||
      Object.entries(edit).some(([k,v]) => k !== "notify" && original[k as keyof typeof original] !== v)) unavailable();
  notify = edit.notify;
  return (notify ? notifying : initial).items[0];
}

export async function previewAlertRuleImpact(input: RuleImpactPreviewRequest) {
  if (input.measurement_id !== initial.items[0].measurement_id || input.scope_type !== "global" || input.scope_id) unavailable();
  return impact;
}

export async function createAlertRule() { unavailable(); }
export async function deleteAlertRule() { unavailable(); }
export async function getAlertRule() { unavailable(); }
export async function getAlertEvents() { unavailable(); }

import type { AttentionItem, AttentionWindow } from "../../api/alerts";
import type { GardenHealthResponse } from "../../api/gardenHealth";
import type { AlertClosureReason } from "../../api/types";
import { isLiving } from "../../lib/livingAssessment";
import type { Topology } from "../journal/journalLinks";
import { measurementKind } from "../nodes/measurementBoard";
import { alertClosureLabel } from "./alertEpisodePresentation";
import { attentionTargets } from "./attentionTargets";

export const CLOSED_LIMIT = 10;
export const WINDOW_DAYS = 7;

export function closureLabel(reason: AlertClosureReason | null) {
  const text = alertClosureLabel(reason);
  if (reason === "manual") return text + " (legacy)";
  if (reason === "legacy_duplicate") return text + " (legacy duplicate)";
  if (reason === "node_generation_changed") return text + " (new generation)";
  return text;
}

// D-8 uses the Hub's actual node finding, never a deadline, transport
// status or alert inferred from a device list. A current threshold breach
// without an open episode is also an assessment, with a distinct label.
function findings(health: GardenHealthResponse, topology?: Topology) {
  return health.gardens.flatMap(garden => {
    const nodes = [...garden.unassigned_nodes, ...garden.systems.flatMap(s => s.nodes)];
    return nodes.flatMap(({ living, node_id, registration_id }) => {
      if (!isLiving(living) || living.node_id !== node_id) return [];
      const monitoring = living.status === "amber" && ["overdue", "failed", "offline", "stale"].includes(living.reason);
      const threshold = living.reason === "threshold" && (living.status === "red" || living.status === "amber");
      if (!monitoring && !threshold) return [];
      const system = garden.systems.find(s => s.nodes.some(n => n.node_id === node_id));
      const owner = topology?.nodes?.find(n => n.node_id === node_id && n.garden_id === garden.garden_id
        && n.system_id === (system?.system_id ?? null)
        && n.provisioning_state === "provisioned" && n.registration_id && n.registration_id === registration_id);
      const offline = [system?.completeness.primary_reason, garden.completeness.primary_reason]
        .find(r => monitoring && r?.type === "offline_node" && r.node_id === node_id
          && r.garden_id === garden.garden_id && r.system_id === (system?.system_id ?? null)
          && r.connectivity_status === "offline");
      return [{
        id: "assessment:" + node_id, message: offline?.message ?? living.message, garden: garden.name, monitoring,
        critical: living.status === "red",
        href: owner?.registration_id ? "/nodes/" + encodeURIComponent(node_id)
          + "?" + new URLSearchParams({ registration: owner.registration_id }) : undefined,
      }];
    });
  });
}

export function attentionView(
  data: AttentionWindow | undefined,
  health: GardenHealthResponse | undefined,
  online: boolean,
  fresh: boolean,
  topology?: Topology,
) {
  const matched = !!(online && fresh && data?.attention_revision &&
    health?.attention_revision === data.attention_revision && isLiving(health.living));
  const current = online && fresh;
  const project = (row: AttentionItem) => {
    const { alert_episode: e, context, title } = row;
    const targets = attentionTargets(row, matched ? topology : undefined);
    const verified = targets.measurement && e.binding?.unit === e.unit_snapshot
      ? data?.verified_measurements?.[e.alert_event_id] : undefined;
    const location = [context.garden, context.system, context.node]
      .flatMap(entity => entity ? [entity.snapshot_name || entity.entity_id] : []);
    return {
      event: { ...e, title }, unit: e.unit_snapshot, history: targets.history,
      href: verified ? targets.measurement : targets.node,
      measurement: verified?.display_name, kind: verified && measurementKind(verified),
      context: location.length ? location : ["Location unavailable"],
      removed: context.node?.availability === "deleted" && !!context.node.registration_id,
    };
  };
  const active = data?.active.items.map(project) ?? [];
  const closed = data?.recent.items.map(project) ?? [];
  const activeComplete = current && !!data?.active.complete && active.length === data.active.total;
  const recentCount = data?.recent.total ?? 0;
  const closedComplete = current && !!data?.recent.complete && data.recent.total !== null
    && closed.length === Math.min(CLOSED_LIMIT, recentCount);
  const reasons = matched ? findings(health!, topology) : [];
  const living = matched ? health?.living : undefined;
  const clear = activeComplete && closedComplete && !active.length && !reasons.length
    && living?.status === "green" && !living.data_gap && living.open_alert_count === 0;
  const gap = living?.data_gap;
  const notice = !living ? "Current assessment unavailable."
    : living.status === "neutral" || (living.reason === "open_alert" && !active.length)
      ? living.message : gap && !reasons.some(f => f.message === gap) ? gap : undefined;
  return {
    active, closed, activeComplete, closedComplete, recentCount, online, current, clear,
    reasons, notice, zone: data?.timezone, now: data?.hub_now,
  };
}

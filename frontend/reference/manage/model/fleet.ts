/**
 * The fixture hub's `GET /api/fleet` answer (FLEET_CONTRACT.md §29–§30).
 *
 * Every section, setup stage, reason, severity, title and detail is the
 * real hub's (../fixtures/fleet-hub.json, written by
 * hub/tests/test_alpha_p4_reference_fixtures.py). This module never
 * classifies a node. It composes the answer for the current fixture hub:
 *
 *  - a seeded node the session has not touched → the hub's own item for
 *    the seed, verbatim;
 *  - a node the P3 wizard or a data event changed, or one it added → the
 *    hub's answer for that lifecycle state (`templates`), with this node's
 *    identity and placement. The state comes from the same records the
 *    hub would read: provisioning, the latest configuration attempt's
 *    `sync_status`, and which expected readings exist;
 *  - order, counts and the needs-attention filter as the hub computes
 *    them (service.py `sort_key`, §30.1, §30.3).
 *
 * test:ds-v2-manage proves both paths against the hub's full answers.
 */
import type { FleetItem, FleetOperator, FleetReason, FleetResponse } from "../../../src/api/fleet";
import { readOperationIn, type HubState } from "../../first/hub";
import { FIXTURE_NOW, workshopScenario, type WorkshopScenarioId } from "../fixtures/seeds";
import fleetHubJson from "../fixtures/fleet-hub.json";

type Template = Pick<FleetItem, "section" | "setup" | "operator"> & { expected_contact: FleetItem["technical_context"]["expected_contact"] };
type FleetHub = {
  generated_at: string;
  artifact: { version: string; build_hash: string };
  boards: Record<string, string>;
  conditions: string[];
  responses: Record<string, Record<string, FleetResponse>>;
  attention: Record<string, Record<string, FleetResponse>>;
  templates: Record<string, Record<string, Template>>;
  /** P4.2-OE1: the Fleet service's firmware words and reason order (`firmware_reasons`, `REASON_DEFINITIONS`). */
  firmware: {
    /** `<running version>|<build>><artifact version>|<build>` ("none" for no running firmware) → the hub's firmware reasons. */
    reasons: Record<string, FleetReason[]>;
    /** code → [severity band, rank, needs attention] (service.py). */
    order: Record<string, [number, number, boolean]>;
    /** Whole Fleet answers under another artifact or other running firmware, for the contract test. */
    served: Record<string, FleetResponse>;
  };
};
export const FLEET_HUB = fleetHubJson as unknown as FleetHub;

export type Evidence = { measurements: "available" | "unavailable"; artifact: "present" | "absent" };
export const conditionKey = (e: Evidence) => `measurements=${e.measurements}|artifact=${e.artifact}`;

export type LifecycleKey =
  | "setup:discovered"
  | "setup:awaiting_configuration"
  | "setup:config_sending"
  | "setup:config_awaiting_confirmation"
  | "setup:config_rejected"
  | "setup:awaiting_placement"
  | "operational:awaiting_first_readings"
  | "operational:current"
  | "operational:failed"
  | "operational:camera"
  | "operational:config_rejected"
  | `operational:unavailable:${number}`;

/** The latest configuration attempt the hub holds for a node. */
export function latestOperation(state: HubState, nodeId: string) {
  return Object.values(state.operations)
    .filter((op) => op.attempt.nodeId === nodeId)
    .sort((a, b) => a.attempt.commandId.localeCompare(b.attempt.commandId))
    .at(-1) ?? null;
}

/** Nodes the hub knows: the installation, and discovered nodes not in it yet. */
export function knownNodeIds(state: HubState): string[] {
  return [...new Set([...Object.keys(state.installation.nodes), ...Object.keys(state.discovered)])];
}

/**
 * The lifecycle state of one registration, from the records the hub's
 * Fleet composition reads (service.py `project_setup`, `measurement_reasons`).
 */
export function lifecycleOf(state: HubState, nodeId: string): LifecycleKey | null {
  const node = state.installation.nodes[nodeId];
  if (!node) return state.discovered[nodeId] ? "setup:discovered" : null;
  if (node.provisioning === "discovered") return "setup:discovered";
  const op = latestOperation(state, nodeId);
  const read = op ? readOperationIn(state, op.attempt.commandId) : null;
  const sync = read && read.reach === "ok" ? read.config.sync_status : null;
  if (node.provisioning === "onboarding") {
    switch (sync) {
      case "pending_delivery": return "setup:config_sending";
      case "pending_ack": return "setup:config_awaiting_confirmation";
      case "rejected": return "setup:config_rejected";
      case "in_sync": return "setup:awaiting_placement";
      default: return "setup:awaiting_configuration";
    }
  }
  if (sync === "rejected") return "operational:config_rejected";
  const expected = node.applied?.expected.length ?? node.channels.length;
  if (node.applied?.camera && expected === 0) return "operational:camera";
  const failed = node.channels.filter((c) => c.data.state === "failed").length;
  const never = expected - node.channels.filter((c) => c.data.state !== "never_reported" && c.data.state !== "failed").length - failed;
  if (expected > 0 && failed === expected) return "operational:failed";
  if (failed > 0) return `operational:unavailable:${failed}`;
  if (never > 0) return "operational:awaiting_first_readings";
  return "operational:current";
}

/**
 * What decides a node's Fleet item, as the fixture hub stores it. A seeded
 * node whose signature is unchanged since the hub started still has the
 * hub's seed answer; a change in setup or readings has
 * the hub's answer for its new state.
 */
export function signatureOf(state: HubState, nodeId: string): string {
  const n = state.installation.nodes[nodeId];
  const op = latestOperation(state, nodeId);
  return JSON.stringify([
    n?.provisioning ?? (state.discovered[nodeId] ? "discovered_only" : "absent"),
    // Identity and assignment are rebound separately. Neither changes runtime evidence.
    op?.attempt.commandId ?? null,
    lifecycleOf(state, nodeId),
    n?.channels.map((c) => c.data.state) ?? [],
  ]);
}

export function signatures(state: HubState): ReadonlyMap<string, string> {
  return new Map(knownNodeIds(state).map((id) => [id, signatureOf(state, id)]));
}

/** The hub's answer for a node in a lifecycle state, with its identity and placement. */
export function templateItem(state: HubState, nodeId: string, evidence: Evidence): FleetItem | null {
  const key = lifecycleOf(state, nodeId);
  const t = key ? FLEET_HUB.templates[conditionKey(evidence)][key] : undefined;
  if (!t) return null;
  const node = state.installation.nodes[nodeId];
  const board = node?.boardProfileId ?? state.discovered[nodeId]?.board.profileId ?? null;
  const garden = node ? state.installation.gardens.find((g) => g.id === node.gardenId) : undefined;
  const system = node?.systemId ? state.installation.systems.find((s) => s.id === node.systemId) : undefined;
  const setup = t.section === "setup";
  const base = {
    node_id: nodeId,
    identity: {
      // A node gets its name when its metadata is saved (P3's PATCH before POST /config); a discovered-only node has none.
      display_name: node ? node.name : null,
      fallback_label: `Node ${nodeId}`,
      hardware_label: setup && board ? FLEET_HUB.boards[board] ?? null : null,
    },
    placement: {
      scope: system ? "system" as const : garden ? "garden_wide" as const : "unplaced" as const,
      garden_id: garden?.id ?? null,
      garden_name: garden?.name ?? null,
      system_id: system?.id ?? null,
      system_name: system?.name ?? null,
    },
    technical_context: {
      power_policy: "wired" as const,
      battery_percent: null,
      // Every template state follows a fresh exchange with this hub.
      last_contact_at: FIXTURE_NOW,
      connectivity_status: setup ? null : "online" as const,
      expected_contact: t.expected_contact,
    },
  };
  return t.section === "setup"
    ? { ...base, section: "setup", setup: t.setup!, operator: null }
    : { ...base, section: "operational", setup: null, operator: t.operator! };
}

/* ---------- Firmware facts from the OTA fixture hub (P4.2-OE1) ---------- */

/**
 * The firmware the OTA fixture hub reports, for an installation it runs:
 * its current file (null: none, so firmware isn't compared) and each
 * node's running labels. With these, the Workshop and the Firmware page
 * describe one hub: an upload changes the comparison, an installed update
 * changes what a node runs. Selecting a library file changes neither.
 */
export type FirmwareFacts = {
  artifact: { version: string; build_hash: string } | null;
  running: (nodeId: string) => { version: string | null; build: string | null } | null;
};

const labelKey = (version: string | null, build: string | null) => (version ? `${version}|${build}` : "none");

/**
 * service.py `order_reasons` + `compose_operator`: unique by code (the last
 * wins), ordered by severity band, then rank (`no_contact` first when
 * offline), then code; needs attention when any reason does.
 */
export function composeOperator(reasons: readonly FleetReason[], connectivity: string | null): FleetOperator {
  const order = FLEET_HUB.firmware.order;
  const unique = [...new Map(reasons.map((r) => [r.code, r])).values()];
  const key = (r: FleetReason) => [order[r.code][0], connectivity === "offline" && r.code === "no_contact" ? 0 : order[r.code][1], r.code] as const;
  const ordered = unique.sort((a, b) => {
    const ka = key(a);
    const kb = key(b);
    for (let i = 0; i < ka.length; i += 1) {
      if (ka[i] < kb[i]) return -1;
      if (ka[i] > kb[i]) return 1;
    }
    return 0;
  });
  return { needs_attention: ordered.some((r) => order[r.code][2]), primary_reason: ordered[0] ?? null, secondary_reasons: ordered.slice(1) };
}

const FIRMWARE_CODES = new Set(["firmware_outdated", "firmware_unknown"]);

/** A Fleet item with the hub's firmware reasons for what the node runs against the current file. */
export function withFirmware(item: FleetItem, facts: FirmwareFacts): FleetItem {
  if (item.section !== "operational" || !facts.artifact) return item;
  const run = facts.running(item.node_id);
  const words = run ? FLEET_HUB.firmware.reasons[`${labelKey(run.version, run.build)}>${labelKey(facts.artifact.version, facts.artifact.build_hash)}`] : undefined;
  if (!words) return item;
  const others = [item.operator.primary_reason, ...item.operator.secondary_reasons].filter((r): r is FleetReason => r !== null && !FIRMWARE_CODES.has(r.code));
  return { ...item, operator: composeOperator([...others, ...words], item.technical_context.connectivity_status) };
}

/** The hub's stable order (service.py `sort_key`; FLEET_CONTRACT.md §30.3). Never severity. */
export function hubOrder(items: readonly FleetItem[]): FleetItem[] {
  const key = (i: FleetItem) => [i.section === "setup" ? 0 : 1, i.identity.display_name === null ? 1 : 0, i.identity.display_name?.toLocaleLowerCase("en") ?? "", i.node_id] as const;
  return [...items].sort((a, b) => {
    const ka = key(a);
    const kb = key(b);
    for (let i = 0; i < ka.length; i += 1) {
      if (ka[i] < kb[i]) return -1;
      if (ka[i] > kb[i]) return 1;
    }
    return 0;
  });
}

export type ComposeInput = {
  state: HubState;
  scenario: WorkshopScenarioId;
  evidence: Evidence;
  /** Signatures when this fixture hub started (see `signatureOf`). */
  initial: ReadonlyMap<string, string>;
  attention?: boolean;
  /** For an installation the OTA fixture hub runs: its firmware facts decide the comparison (P4.2-OE1). */
  firmware?: FirmwareFacts;
};

/** One `GET /api/fleet[?attention=true]` answer of the fixture hub; `gaps` lists nodes it has no hub answer for. */
export function composeFleet({ state, scenario, evidence: asked, initial, attention = false, firmware }: ComposeInput): { response: FleetResponse; gaps: string[] } {
  const seedId = workshopScenario(scenario).seed;
  const evidence: Evidence = firmware ? { ...asked, artifact: firmware.artifact ? "present" : "absent" } : asked;
  const seeded = FLEET_HUB.responses[seedId][conditionKey(evidence)];
  const seedItems = new Map(seeded.items.map((i) => [i.node_id, i]));
  const gaps: string[] = [];
  const items: FleetItem[] = [];
  for (const id of new Set([...seedItems.keys(), ...knownNodeIds(state)])) {
    const own = seedItems.get(id);
    if (own && initial.get(id) === signatureOf(state, id)) {
      const node = state.installation.nodes[id];
      if (own.section !== "operational" || !node) {
        items.push(own);
        continue;
      }
      const garden = state.installation.gardens.find((g) => g.id === node.gardenId);
      const system = state.installation.systems.find((s) => s.id === node.systemId);
      let operator = own.operator;
      if (node.configRejected !== undefined) {
        const reasons = [operator.primary_reason, ...operator.secondary_reasons].filter((r): r is FleetReason => !!r && r.code !== "config_rejected");
        const rejected = FLEET_HUB.templates[conditionKey(evidence)]["operational:config_rejected"].operator?.primary_reason;
        if (node.configRejected && rejected) reasons.push(rejected);
        operator = composeOperator(reasons, own.technical_context.connectivity_status);
      }
      items.push({ ...own, operator,
        identity: { ...own.identity, display_name: node.name },
        placement: { scope: system ? "system" : garden ? "garden_wide" : "unplaced",
          garden_id: garden?.id ?? null, garden_name: garden?.name ?? null,
          system_id: system?.id ?? null, system_name: system?.name ?? null },
      });
      continue;
    }
    const item = templateItem(state, id, evidence);
    if (item) items.push(item);
    else if (lifecycleOf(state, id)) gaps.push(id);
  }
  const all = hubOrder(firmware ? items.map((i) => withFirmware(i, firmware)) : items);
  const counts = {
    setup: all.filter((i) => i.section === "setup").length,
    operational: all.filter((i) => i.section === "operational").length,
    needs_attention: all.filter((i) => i.section === "operational" && i.operator.needs_attention).length,
  };
  const shown = attention ? all.filter((i) => i.section === "operational" && i.operator.needs_attention) : all;
  return { response: { generated_at: seeded.generated_at, evidence: seeded.evidence, counts, items: shown }, gaps };
}

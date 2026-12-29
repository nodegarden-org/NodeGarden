/**
 * Hardware Workshop. The Hub owns sections, operator verdicts and attention.
 * Mirror the accepted P5 presentation with production Fleet data and routes.
 */
import type {
  FleetItem, FleetOperationalItem, FleetReasonCode, FleetReasonSeverity,
  FleetSetupItem, FleetSetupStage, FleetTechnicalContext,
} from "../../api/fleet";
import type { HardwareStatus, HardwareStatusSymbol, HardwareStatusTone } from "../../design-system/product/HardwareStatus";
import { boardMotif, type BoardIdentity } from "../illustrations/catalog";
import { nodeDestination } from "./detailViewModel";
import {
  filterFleetItems, fleetDisplayName, fleetPlacementLabel, fleetPowerLabel, partitionFleetItems,
} from "./fleetPresentation";

/* ---------------- Time (relative to the hub's answer, so it is deterministic) ---------------- */

export function minutesAgo(minutes: number): string {
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${Math.round(minutes)} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.floor(hours / 24);
  return `${days} ${days === 1 ? "day" : "days"} ago`;
}

/** Use the clock from the same Hub response as the contact. */
export function contactLabel(context: FleetTechnicalContext, generatedAt: string): string {
  if (!context.last_contact_at) return "Contact time unavailable";
  const elapsed = Date.parse(generatedAt) - Date.parse(context.last_contact_at);
  if (!Number.isFinite(elapsed)) return "Contact time unavailable";
  const minutes = Math.max(0, elapsed / 60_000);
  return `${context.connectivity_status === "offline" ? "Last seen" : "Seen"} ${minutesAgo(minutes)}`;
}

/* ---------------- Status (the hub's state and reason, shown; never judged) ---------------- */

/**
 * The status anchor for a node (P4.1-OE1). Precedence is the hub's: its
 * primary reason, else its setup stage, else no deviation. Tone follows
 * the hub's severity; the symbol only says what kind of thing the reason
 * is (unknown evidence, firmware, waiting, a problem). Nothing here
 * decides whether something is a problem.
 */
const UNKNOWN_EVIDENCE: ReadonlySet<FleetReasonCode> = new Set(["connectivity_unknown", "firmware_unknown", "applied_coverage_unknown", "assessment_unavailable"]);
const TONE: Record<FleetReasonSeverity, HardwareStatusTone> = { error: "error", warning: "warning", info: "info" };

export function operationalStatus(item: FleetOperationalItem): HardwareStatus {
  const reason = item.operator.primary_reason;
  const more = item.operator.secondary_reasons.length;
  if (!reason) {
    // No deviation: "Connected" is the hub's own connectivity fact, not a verdict on the garden.
    return item.technical_context.connectivity_status === "online"
      ? { tone: "ok", symbol: "check", text: "Connected", more }
      : { tone: "neutral", symbol: "unknown", text: "No reported deviation", more };
  }
  const symbol: HardwareStatusSymbol = UNKNOWN_EVIDENCE.has(reason.code)
    ? "unknown"
    : reason.code === "firmware_outdated"
      ? "update"
      : reason.code === "awaiting_first_readings"
        ? "pending"
        : reason.severity === "info" ? "info" : "alert";
  // Unknown evidence stays neutral unless the hub says it needs attention.
  const tone = symbol === "unknown" && reason.severity === "info" ? "neutral" : TONE[reason.severity];
  return { tone, symbol, text: reason.title, more };
}

export type SetupKind = "pending" | "running" | "rejected";
export function setupKindOf(stage: FleetSetupStage): SetupKind {
  if (stage === "config_sending" || stage === "config_awaiting_confirmation") return "running";
  if (stage === "config_rejected") return "rejected";
  return "pending";
}

export function setupStatus(item: FleetSetupItem): HardwareStatus {
  const kind = setupKindOf(item.setup.stage);
  if (kind === "running") return { tone: "operation", symbol: "working", text: item.setup.title };
  if (kind === "rejected") return { tone: item.setup.severity === "warning" ? "warning" : "info", symbol: "alert", text: item.setup.title };
  return { tone: "info", symbol: "pending", text: item.setup.title };
}

/** Hub unavailable: the last answer, said as last known, never as current health. */
export function historicalStatus(status: HardwareStatus): HardwareStatus {
  return { tone: "neutral", symbol: "history", text: `Last known: ${status.text}`, more: status.more };
}

export type CardContext = { generatedAt: string; historical: boolean };
export type WorkshopCard = {
  id: string;
  section: FleetItem["section"];
  name: string;
  unnamed: boolean;
  boardIdentity: BoardIdentity;
  board: string | null;
  placement: string;
  garden: string;
  place: string | null;
  firmware: string | null;
  power: string | null;
  contact: string;
  status: HardwareStatus;
  attention: boolean;
  setupKind: SetupKind | null;
  setupDetail: string | null;
  action: { kind: "open"; href: string } | { kind: "continue"; href: string; label: string };
};

function actionOf(item: FleetItem): WorkshopCard["action"] {
  if (item.section === "setup") {
    // The existing wizard reconciles the operation. Navigation itself sends nothing.
    const kind = setupKindOf(item.setup.stage);
    const label = kind === "running" ? "Check on this setup"
      : kind === "rejected" ? "See what happened"
      : item.setup.stage === "discovered" ? "Continue setup" : "Resume setup";
    return { kind: "continue", href: `/onboarding/${encodeURIComponent(item.node_id)}${kind === "pending" ? "" : "?resume=setup"}`, label };
  }
  // Overview contains connection and power. Node Detail resolves tab availability
  // against the current registration, including a missing measurement tab.
  const area = item.operator.primary_reason?.evidence_tab;
  const tab = area === "readings" || area === "config" ? area : "overview";
  return { kind: "open", href: nodeDestination(item.node_id, tab, "").pathname };
}

export function cardOf(item: FleetItem, ctx: CardContext): WorkshopCard {
  const identity = item.identity;
  const source = identity.board_identity_source ?? "unknown";
  const boardIdentity: BoardIdentity = {
    board_identity_source: source,
    board_profile_id: source === "reported" || source === "manual"
      ? identity.board_profile_id ?? null : null,
  };
  const motif = boardMotif(boardIdentity);
  const p = item.placement;
  const context = item.technical_context;
  const status = item.section === "setup" ? setupStatus(item) : operationalStatus(item);
  return {
    id: item.node_id,
    section: item.section,
    name: fleetDisplayName(item),
    unnamed: identity.display_name === null,
    boardIdentity,
    board: motif.id === "board.default" ? null : motif.label,
    garden: p.garden_name ?? "Not placed",
    place: p.scope === "garden_wide" ? "Garden-wide" : p.system_name,
    placement: fleetPlacementLabel(p) ?? (item.section === "setup" ? "Not placed yet" : "Placement unavailable"),
    firmware: context.fw_version?.trim() || null,
    power: fleetPowerLabel(context),
    contact: contactLabel(context, ctx.generatedAt),
    status: ctx.historical ? historicalStatus(status) : status,
    attention: item.operator?.needs_attention ?? false,
    setupKind: item.setup ? setupKindOf(item.setup.stage) : null,
    setupDetail: item.setup?.detail ?? null,
    action: actionOf(item),
  };
}

/* ---------------- Arrangement ---------------- */

export type GroupBy = "none" | "garden" | "system" | "technical";
export type SortBy = "name" | "placement";
export const GROUP_OPTIONS: ReadonlyArray<{ value: GroupBy; label: string }> = [
  { value: "none", label: "No grouping" },
  { value: "garden", label: "Garden" },
  { value: "system", label: "System" },
  { value: "technical", label: "Technical status" },
];
export const SORT_OPTIONS: ReadonlyArray<{ value: SortBy; label: string }> = [
  { value: "name", label: "Name" },
  { value: "placement", label: "Placement" },
];

export type WorkshopView = { search: string; gardenId: string; groupBy: GroupBy; sortBy: SortBy };
export const DEFAULT_VIEW: WorkshopView = { search: "", gardenId: "all", groupBy: "none", sortBy: "name" };

export type TechnicalGroup = "attention" | "notes" | "quiet";
const TECHNICAL_LABEL: Record<TechnicalGroup, string> = {
  attention: "Needs technical attention",
  notes: "For information",
  quiet: "No reported deviation",
};

/** The hub's own classification: needs_attention, else an info reason, else none. */
export function technicalGroupOf(item: FleetOperationalItem): TechnicalGroup {
  if (item.operator.needs_attention) return "attention";
  return item.operator.primary_reason ? "notes" : "quiet";
}

export type CardGroup = { id: string; label: string | null; cards: WorkshopCard[] };

export type Arrangement = {
  setup: WorkshopCard[];
  groups: CardGroup[];
  /** Cards shown after search. */
  shown: number;
  /** Operational nodes the hub listed (before search). */
  total: number;
  /** Nodes whose technical group changed since the person grouped (they stay put until regrouping). */
  moved: string[];
};

function placementKey(item: FleetItem): string {
  const p = item.placement;
  return `${p.garden_name ?? "￿"}\u0000${p.system_name ?? ""}`;
}

/**
 * Arrange one hub answer. `snapshot` holds each node's technical group at
 * the moment the person chose Technical grouping (or regrouped).
 */
export function arrange(items: readonly FleetItem[], view: WorkshopView, ctx: CardContext, snapshot: ReadonlyMap<string, TechnicalGroup> = new Map()): Arrangement {
  const filtered = filterFleetItems([...items], { search: view.search, gardenId: view.gardenId });
  const { setup, operational } = partitionFleetItems(filtered);
  const total = items.filter((i) => i.section === "operational").length;
  // Hub order is the Name sort; Placement is a stable re-sort on top of it.
  const sorted = view.sortBy === "placement"
    ? operational.map(item => ({ item, key: placementKey(item) }))
      .sort((a, b) => a.key < b.key ? -1 : a.key > b.key ? 1 : 0)
      .map(({ item }) => item)
    : operational;
  const card = (i: FleetItem) => cardOf(i, ctx);
  const moved: string[] = [];
  let groups: CardGroup[];
  switch (view.groupBy) {
    case "garden": {
      const by = new Map<string, CardGroup>();
      for (const i of sorted) {
        const key = i.placement.garden_id === null ? "unplaced" : `id-${i.placement.garden_id}`;
        if (!by.has(key)) by.set(key, { id: `garden-${key}`, label: i.placement.garden_name ?? "Not placed", cards: [] });
        by.get(key)!.cards.push(card(i));
      }
      groups = [...by.values()].sort((a, b) => (a.id === "garden-unplaced" ? 1 : b.id === "garden-unplaced" ? -1 : a.label!.localeCompare(b.label!)));
      break;
    }
    case "system": {
      const by = new Map<string, CardGroup>();
      for (const i of sorted) {
        const p = i.placement;
        const key = p.system_id ? `system-${encodeURIComponent(JSON.stringify([p.garden_id, p.system_id]))}` : p.garden_id ? `direct-${p.garden_id}` : "unplaced";
        const label = p.system_name ? `${p.garden_name} · ${p.system_name}` : p.garden_name ? `${p.garden_name} · Directly in the Garden` : "Not placed";
        if (!by.has(key)) by.set(key, { id: key, label, cards: [] });
        by.get(key)!.cards.push(card(i));
      }
      groups = [...by.values()].sort((a, b) => (a.id === "unplaced" ? 1 : b.id === "unplaced" ? -1 : a.label!.localeCompare(b.label!)));
      break;
    }
    case "technical": {
      const by: Record<TechnicalGroup, WorkshopCard[]> = { attention: [], notes: [], quiet: [] };
      for (const i of sorted) {
        const now = technicalGroupOf(i);
        const held = snapshot.get(i.node_id) ?? now;
        if (held !== now) moved.push(i.node_id);
        by[held].push(card(i));
      }
      groups = (Object.keys(by) as TechnicalGroup[]).filter((k) => by[k].length > 0).map((k) => ({ id: `technical-${k}`, label: TECHNICAL_LABEL[k], cards: by[k] }));
      break;
    }
    default:
      groups = sorted.length ? [{ id: "all", label: null, cards: sorted.map(card) }] : [];
  }
  return { setup: setup.map(card), groups, shown: setup.length + operational.length, total, moved };
}

/** Snapshot of the technical groups now (when the person groups or regroups). */
export function technicalSnapshot(items: readonly FleetItem[]): Map<string, TechnicalGroup> {
  return new Map(items.filter((i): i is FleetOperationalItem => i.section === "operational").map((i) => [i.node_id, technicalGroupOf(i)]));
}

export const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

/** The setup continuation's words (P4.1-OE1 §5): pending, running and rejected told apart; never reassuring about a failure. */
export function continuationCopy(kind: SetupKind, cards: readonly Pick<WorkshopCard, "name" | "setupDetail">[], historical: boolean): { title: string; lead: string } {
  const one = cards.length === 1 ? cards[0] : null;
  if (historical) {
    return { title: "Setup status unknown", lead: `Your hub hasn't confirmed what happened to ${one ? "this setup" : "these setups"}. This is what it last reported.` };
  }
  switch (kind) {
    case "pending":
      return { title: "Let's finish setting up.", lead: `${plural(cards.length, "node is", "nodes are")} waiting for you.${one ? "" : " Choose one to continue."}` };
    case "running":
      return one
        ? { title: `Setting up ${one.name}`, lead: one.setupDetail ?? "" }
        : { title: "Setups in progress", lead: `Your hub is working on ${cards.length} configurations.` };
    case "rejected":
      return one
        ? { title: `${one.name} wasn't set up`, lead: one.setupDetail ?? "" }
        : { title: `${cards.length} setups weren't completed`, lead: "Each node refused the configuration it was sent." };
  }
}

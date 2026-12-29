/**
 * Hardware Workshop presentation (UX W08.1, FLEET_CONTRACT.md §9–§10,
 * §25, §30). Pure: it arranges the hub's Fleet answer and never judges a
 * node.
 *
 *  - Sections stay the hub's (`section`); the setup section exists only
 *    when the hub lists setup items (§5.1).
 *  - Default order is the hub's (§30.3). Grouping (None / Garden / System
 *    / Technical) is independent of the sort (Name / Placement); neither
 *    sorts by severity.
 *  - Technical grouping holds each node where it was when the person
 *    grouped. A live status change updates the card in place and is
 *    announced; the node moves only when the person regroups.
 *  - Search is a presentation filter over the loaded list (§30.2), the
 *    production `filterFleetItems`; needs-attention is the hub's filter.
 *  - Status (P4.1-OE1): the hub's primary reason, else its setup stage,
 *    else "Connected" when the hub reports the node online. Tone is the
 *    hub's severity; the symbol only names the kind of reason. A
 *    historical answer is always "Last known" (FLEET §10 superseded for
 *    presentation, ledger §8.26).
 */
import type { FleetItem, FleetOperationalItem, FleetReasonCode, FleetReasonSeverity, FleetSetupItem, FleetSetupStage, FleetTechnicalContext } from "../../../src/api/fleet";
import { filterFleetItems, fleetDisplayName, fleetPlacementLabel, fleetPowerLabel, partitionFleetItems } from "../../../src/features/nodes/fleetPresentation";
import type { ArtKind, HardwareStatus, HardwareStatusSymbol, HardwareStatusTone } from "../../../src/design-system";
import type { World } from "../../daily/world";
import type { HubState } from "../../first/hub";
import { boardArt, boardTile } from "../../first/model/boards";
import { BOARD_PROFILES, type BoardProfileId } from "../../first/fixtures/discovery";
import { nodeRouteId } from "../../first/fixtures/installWorld";
import { latestOperation } from "./fleet";

/* ---------------- Time (relative to the hub's answer, so it is deterministic) ---------------- */

export function minutesAgo(minutes: number): string {
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${Math.round(minutes)} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.floor(hours / 24);
  return `${days} ${days === 1 ? "day" : "days"} ago`;
}

/** The production wording (`fleetContactLabel`), measured against the hub's `generated_at` instead of the browser clock. */
export function contactLabel(context: FleetTechnicalContext, generatedAt: string): string {
  if (!context.last_contact_at) return "Contact time unavailable";
  const minutes = Math.max(0, (Date.parse(generatedAt) - Date.parse(context.last_contact_at)) / 60_000);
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

/* ---------------- Cards ---------------- */

export type CardAction =
  | { kind: "open"; href: string }
  /** A node the hub knows that is not set up yet: P3 Meet for this node. */
  | { kind: "continue"; nodeId: string; label: string }
  /** A setup the hub is still working on, or finished with a result to read: its own operation. */
  | { kind: "operation"; href: string; label: string };

export type WorkshopCard = {
  id: string;
  section: "setup" | "operational";
  name: string;
  /** No name yet: the stable fallback label, shown as an identifier. */
  unnamed: boolean;
  art: ArtKind;
  /** The board as P3 names it ("ESP32 DevKit · 30-pin"), from the hub's board identity. */
  board: string | null;
  /** "Terrace Garden · Strawberry Tower" (search, sort, setup rows). */
  placement: string;
  garden: string;
  /** System, "Garden-wide", or nothing. */
  place: string | null;
  /** Runtime facts the hub keeps (§9). Setup items carry no connectivity (§8). */
  firmware: string | null;
  power: string | null;
  contact: string;
  status: HardwareStatus;
  /** The hub's needs-attention flag (operational items). */
  attention: boolean;
  setupKind: SetupKind | null;
  /** The hub's words for a setup stage. */
  setupDetail: string | null;
  action: CardAction;
};

export type CardContext = { state: HubState; world: World; generatedAt: string; firmwareOf?: (nodeId: string) => string | null };

function boardOf(state: HubState, nodeId: string): string | null {
  return state.installation.nodes[nodeId]?.boardProfileId ?? state.discovered[nodeId]?.board.profileId ?? null;
}

function boardLabel(profile: string | null): string | null {
  return profile && profile in BOARD_PROFILES ? boardTile(profile as BoardProfileId).label : null;
}

/** The firmware version a discovered node announced ("0.2.3 (build …)"), or nothing. */
export function announcedFirmware(text: string | null | undefined): string | null {
  return text && text !== "Not reported" ? text.replace(/ \(build [^)]*\)$/, "") : null;
}

/** The Node Detail tab for a reason's evidence area (§25), only where that tab exists for the node. */
export function evidenceTab(item: FleetOperationalItem, world: World): string | undefined {
  const area = item.operator.primary_reason?.evidence_tab;
  const node = world.nodes.get(nodeRouteId(item.node_id));
  if (area === "readings") return node && node.channelIds.length > 0 ? "measurements" : undefined;
  if (area === "config") return "configuration";
  return undefined; // node-info: the Overview carries connection and power.
}

function placeOf(p: FleetItem["placement"]): { garden: string; place: string | null } {
  if (!p.garden_name) return { garden: "Not placed", place: null };
  return { garden: p.garden_name, place: p.scope === "system" && p.system_name ? p.system_name : p.scope === "garden_wide" ? "Garden-wide" : null };
}

export function cardOf(item: FleetItem, ctx: CardContext): WorkshopCard {
  const profile = boardOf(ctx.state, item.node_id);
  const camera = ctx.state.installation.nodes[item.node_id]?.applied?.camera;
  const common = {
    id: item.node_id,
    name: fleetDisplayName(item),
    unnamed: item.identity.display_name === null,
    art: camera ? ("node_camera" as const) : boardArt(profile),
    board: boardLabel(profile) ?? item.identity.hardware_label,
    ...placeOf(item.placement),
    firmware: ctx.firmwareOf?.(item.node_id) ?? announcedFirmware(ctx.state.discovered[item.node_id]?.firmware),
    power: fleetPowerLabel(item.technical_context),
  };
  if (item.section === "setup") {
    return { ...common, ...setupCard(item, ctx.state, ctx.generatedAt) };
  }
  const tab = evidenceTab(item, ctx.world);
  return {
    ...common,
    section: "operational",
    placement: fleetPlacementLabel(item.placement) ?? "Placement unavailable",
    contact: contactLabel(item.technical_context, ctx.generatedAt),
    status: operationalStatus(item),
    attention: item.operator.needs_attention,
    setupKind: null,
    setupDetail: null,
    action: { kind: "open", href: `#/nodes/${nodeRouteId(item.node_id)}${tab ? `?tab=${tab}` : ""}` },
  };
}

function setupCard(item: FleetSetupItem, state: HubState, generatedAt: string): Pick<WorkshopCard, "section" | "placement" | "contact" | "status" | "attention" | "setupKind" | "setupDetail" | "action"> {
  const op = latestOperation(state, item.node_id);
  // A sent configuration has its own living operation (P3 Apply); before that, setup continues at Meet.
  const sent = op && item.setup.stage !== "discovered" && item.setup.stage !== "awaiting_configuration";
  const action: CardAction = sent
    ? { kind: "operation", href: `#/setup/apply?op=${op.attempt.commandId}`, label: setupKindOf(item.setup.stage) === "rejected" ? "See what happened" : "Check on this setup" }
    : { kind: "continue", nodeId: item.node_id, label: item.setup.stage === "discovered" ? "Continue setup" : "Resume setup" };
  return {
    section: "setup",
    placement: fleetPlacementLabel(item.placement) ?? "Not placed yet",
    // Last contact only: a setup item carries no connectivity verdict (§8).
    contact: contactLabel({ ...item.technical_context, connectivity_status: null }, generatedAt),
    status: setupStatus(item),
    attention: false,
    setupKind: setupKindOf(item.setup.stage),
    setupDetail: item.setup.detail,
    action,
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

export type WorkshopView = { search: string; groupBy: GroupBy; sortBy: SortBy };
export const DEFAULT_VIEW: WorkshopView = { search: "", groupBy: "none", sortBy: "name" };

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
  const filtered = filterFleetItems([...items], { search: view.search, gardenId: "all" });
  const { setup, operational } = partitionFleetItems(filtered);
  const total = items.filter((i) => i.section === "operational").length;
  // Hub order is the Name sort; Placement is a stable re-sort on top of it.
  const sorted = view.sortBy === "placement"
    ? operational.map((item, index) => ({ item, index })).sort((a, b) => (placementKey(a.item) < placementKey(b.item) ? -1 : placementKey(a.item) > placementKey(b.item) ? 1 : a.index - b.index)).map((x) => x.item)
    : operational;
  const card = (i: FleetItem) => cardOf(i, ctx);
  const moved: string[] = [];
  let groups: CardGroup[];
  switch (view.groupBy) {
    case "garden": {
      const by = new Map<string, CardGroup>();
      for (const i of sorted) {
        const key = i.placement.garden_id ?? "unplaced";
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
        const key = p.system_id ? `system-${p.system_id}` : p.garden_id ? `direct-${p.garden_id}` : "unplaced";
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
    return { title: "Setup status unknown", lead: `Your hub isn't answering, so what happened to ${one ? "this setup" : "these setups"} isn't known. This is what it last reported.` };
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

/** One calm summary line from the hub's counts (hub-wide, §30.1). */
export function countsLine(counts: { setup: number; operational: number; needs_attention: number }): string {
  const parts = [`${counts.operational} ${counts.operational === 1 ? "node" : "nodes"}`];
  if (counts.needs_attention > 0) parts.push(`${counts.needs_attention} ${counts.needs_attention === 1 ? "needs" : "need"} technical attention`);
  if (counts.setup > 0) parts.push(`${counts.setup} setting up`);
  return parts.join(" · ");
}

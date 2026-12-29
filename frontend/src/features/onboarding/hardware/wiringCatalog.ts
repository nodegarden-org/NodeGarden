import type { PlannedDevice, ResolvedTerminal, SharedNet, WiringPlan } from "../../../api/wiringPlan";
import type { ArtKind } from "../../../design-system/product/types";
import type { WireRole } from "../../../design-system/product/Setup";
import type { SensorCatalog } from "./sensorCatalog";

/** The visible number belongs to the checked plan, not the instance key. */
export function deviceNumber(plan: WiringPlan, device: PlannedDevice): number | null {
  const copies = plan.devices.filter((d) => d.recipe_id === device.recipe_id);
  return copies.length > 1 ? copies.indexOf(device) + 1 : null;
}

export function lowerFirst(text: string): string {
  return /^[A-Za-z][A-Z]/.test(text) ? text : text.charAt(0).toLowerCase() + text.slice(1);
}

export function boardArt(id: string | null): ArtKind {
  switch (id) {
    case "bp_devkit30": return "node";
    case "bp_devkit38": return "node_devkit38";
    case "bp_esp32cam": return "node_camera";
    case "bp_firebeetle": return "node_firebeetle";
    default: return "node_generic";
  }
}


export type WiringTask =
  | { kind: "distribution"; id: string; net: SharedNet }
  | { kind: "connect"; id: string; device: PlannedDevice; terminal: ResolvedTerminal; boardLabel: string; viaDistribution: boolean; role: WireRole }
  | { kind: "part"; id: string; device: PlannedDevice; description: string; placement: string; ends: [string, string] };

export type DeviceNotes = {
  device: PlannedDevice;
  unconnected: ResolvedTerminal[];
  moduleLocal: ResolvedTerminal[];
};

/**
 * How one terminal is presented, identically in orientation, guided
 * connection and Full Plan: the plan's label and aliases, whether the
 * module may lack it, and the supply restriction. From plan and recipe
 * data only.
 */
export type TerminalView = {
  label: string;
  /** Other labels printed on some modules (shown as alternatives). */
  printedAliases: readonly string[];
  /** Plan aliases that are not printed labels (e.g. "either wire" on unmarked wires). */
  otherNames: readonly string[];
  /**
   * Plan aliases that are wire COLOURS (P3-OE4): a common convention, not a
   * printed label. They never establish which wire is supply, ground or data.
   */
  wireColours: readonly string[];
  /** Not required: some supported modules don't have it; if present, follow the plan. */
  optional: boolean;
  /** Supply restriction for a power terminal, from the recipe's rail. */
  supply: string | null;
};

/* ---------------- Review evidence ---------------- */

export type WiringReview = {
  fingerprint: string;
  /** The node this review was walked for. */
  nodeId: string | null;
  prepared: boolean;
  oriented: boolean;
  done: readonly string[];
  checks: readonly string[];
  /**
   * Expert path (P3-OE4): the person wired the complete plan from Full
   * plan and says so as a whole. It is NOT a record of individual guided
   * connections (`done` stays as it was): Review tells the two apart.
   */
  planWired: boolean;
  /** The person explicitly finished the final whole-plan check. */
  checksConfirmed: boolean;
  /** Hub marker when the person said power was restored (testimony, not a measurement). */
  powerMarker: number | null;
  /** A fresh announcement of this node AFTER the power marker. */
  returned: { seq: number; nodeId: string } | null;
};

/* ---------------- Final check: one deliberate attestation (P3-OE4) ---------------- */

export type InspectionKind = "labels" | "supply" | "part" | "unconnected" | "distribution" | "loose";
export type InspectionItem = { id: string; kind: InspectionKind; title: string; detail: string };

/* ---------------- Materials, orientation and connection groups (P3-OE4) ---------------- */

export type Material = { id: string; kind: "board" | "sensor" | "part" | "wires" | "shared"; art: ArtKind; name: string; detail: string; quantity: number };

export type OrientTerminal = { label: string; aliases: readonly string[]; colours: readonly string[]; optional: boolean; free: boolean; onModule: boolean; supply: string | null };
export type OrientGroup = { id: string; art: ArtKind; name: string; caption: string; terminals: OrientTerminal[]; notes: string[] };

/** Connection steps grouped by what they belong to: shared points first, then each physical device. */
export type TaskGroup = { id: string; name: string; art: ArtKind; tasks: WiringTask[] };

export function wiringCatalog({ recipe }: SensorCatalog) {


  const unmarked = (device: PlannedDevice) => recipe(device.recipe_id).identification?.terminal_patterns.some((p) => /unmarked/i.test(p)) ?? false;
  const COLOUR = /^(red|black|yellow|white|green|blue|brown|orange|grey|gray|purple)$/i;
  const isColour = (label: string) => COLOUR.test(label.trim());

  const BOARD_3V3 = "Board side · 3V3 (3.3 V only), never 5V or VIN";

  const boardSupply = (device: PlannedDevice, t: ResolvedTerminal) =>
    t.role === "power" && recipe(device.recipe_id).supply_rail === "3v3" &&
    t.target.kind === "shared_net" && t.target.net_kind === "power" && boardLabelOf(t) === "3V3";

  function terminalView(device: PlannedDevice, t: ResolvedTerminal): TerminalView {
    const rail = recipe(device.recipe_id).supply_rail;
    return {
      label: t.terminal,
      printedAliases: unmarked(device) ? [] : t.alt_labels.filter((a) => !isColour(a)),
      otherNames: unmarked(device) ? t.alt_labels : [],
      wireColours: unmarked(device) ? [] : t.alt_labels.filter(isColour),
      optional: !t.required,
      supply: boardSupply(device, t) ? BOARD_3V3 : t.role === "power" && rail ? "Check the supply against the board plan." : null,
    };
  }

  /** One line on how a device is powered; a passive contact takes no power at all. */
  function powerNote(device: PlannedDevice): string {
    const rail = recipe(device.recipe_id).supply_rail;
    if (rail === null) return "Passive dry contact: it takes no power from the board.";
    return rail === "3v3" ? "Powered from 3V3 (3.3 V) only." : `Powered from ${rail}.`;
  }

  /** A plan note that only describes a usual wire colour ("Usually the red wire."): a hint, never an identity. */
  function colourHint(note: string | null): boolean {
    return !!note && /\b(red|black|yellow|white|green|blue|brown|orange)\b/i.test(note) && /usually|sometimes|often/i.test(note);
  }

  /**
   * The caution for a device whose plan lists wire colours (P3-OE4): colours
   * vary between makers, so the person checks the sensor's own documentation.
   */
  function colourCaution(device: PlannedDevice): string | null {
    const coloured = device.resolved_terminals.filter((t) => terminalView(device, t).wireColours.length > 0);
    if (coloured.length === 0) return null;
    const labels = coloured.map((t) => t.terminal);
    return `Wire colours vary between makers. Check your ${lowerFirst(device.beginner_label)}'s label or documentation to tell ${labels.slice(0, -1).join(", ")} and ${labels.at(-1)} apart; don't go by colour alone.`;
  }

  /** The measurements one physical device answers (one sensor, several outputs). */
  function measuresOf(device: PlannedDevice): string[] {
    return device.provides.map((p) => p.measurement);
  }

  /** Board label a terminal ends at, exactly as printed in the plan. */
  function boardLabelOf(t: ResolvedTerminal): string | null {
    switch (t.target.kind) {
      case "gpio":
      case "shared_bus_line":
        return t.target.board_label;
      case "shared_net":
        return t.target.board_labels[0] ?? null;
      default:
        return null;
    }
  }

  function roleOf(t: ResolvedTerminal): WireRole {
    if (t.target.kind === "shared_net") return t.target.net_kind === "power" ? "power" : "ground";
    if (t.role === "power") return "power";
    if (t.role === "ground") return "ground";
    return "signal";
  }

  /** Recipe visual family → schematic sensor art (illustration only). */
  function sensorArt(device: PlannedDevice): ArtKind {
    return recipeArt(device.recipe_id);
  }

  /** The same mapping from a recipe id (Sensor Focus, P3-OE3). */
  function recipeArt(recipeId: string): ArtKind {
    const profile = recipe(recipeId).identification?.visual_profile ?? "";
    if (profile.includes("breakout")) return "sensor_breakout";
    if (profile.includes("probe")) return "sensor_probe";
    if (profile.includes("soil")) return "sensor_blade";
    if (profile.includes("bnc") || profile.includes("conductivity")) return "sensor_interface";
    if (profile.includes("float") || profile.includes("switch")) return "sensor_switch";
    return "sensor_generic";
  }

  /** Human name of one physical instance, numbered only when there are copies. */
  function deviceName(plan: WiringPlan, device: PlannedDevice): string {
    const number = deviceNumber(plan, device);
    return number ? `${device.beginner_label} ${number}` : device.beginner_label;
  }

  /**
   * Tasks in order: shared distribution points first (they must exist
   * before anything lands on them), then per physical device its
   * connections in plan order and its external parts.
   */
  function wiringTasks(plan: WiringPlan): WiringTask[] {
    const distribution = plan.shared_nets.filter((n) => n.distribution_required);
    const distributed = new Set(distribution.map((n) => n.net_id));
    const tasks: WiringTask[] = distribution.map((net) => ({ kind: "distribution", id: `net:${net.net_id}`, net }));
    for (const device of plan.devices) {
      for (const terminal of device.resolved_terminals) {
        if (terminal.target.kind === "not_connected" || terminal.target.kind === "module_local") continue;
        tasks.push({
          kind: "connect",
          id: `${device.instance_key}:${terminal.terminal}`,
          device,
          terminal,
          boardLabel: boardLabelOf(terminal) ?? "",
          viaDistribution: terminal.target.kind === "shared_net" && distributed.has(terminal.target.net_id),
          role: roleOf(terminal),
        });
      }
      for (const part of device.external_parts ?? []) {
        const ends = part.endpoints.map((e) => (e.kind === "sensor_terminal" ? `${e.terminal} (${boardLabelOf({ target: e.target } as ResolvedTerminal) ?? "board"})` : e.board_labels[0] ?? e.net_id)) as [string, string];
        tasks.push({ kind: "part", id: `${device.instance_key}:part:${part.part_id}`, device, description: part.description, placement: part.placement_note, ends });
      }
    }
    return tasks;
  }

  function deviceNotes(plan: WiringPlan): DeviceNotes[] {
    return plan.devices.map((device) => ({
      device,
      unconnected: device.resolved_terminals.filter((t) => t.target.kind === "not_connected"),
      moduleLocal: device.resolved_terminals.filter((t) => t.target.kind === "module_local"),
    }));
  }

  /** Every printed board label the plan uses, for orientation. */
  function boardLabels(plan: WiringPlan): string[] {
    const labels = plan.devices.flatMap((d) => d.resolved_terminals.map(boardLabelOf)).filter((l): l is string => !!l);
    return [...new Set(labels)];
  }

  const emptyReview = (fingerprint: string, nodeId: string | null = null): WiringReview => ({
    fingerprint, nodeId, prepared: false, oriented: false, done: [], planWired: false, checks: [], checksConfirmed: false, powerMarker: null, returned: null,
  });

  /** Changing any final check reopens it, and power-up must follow the new check. */
  function withChecks(review: WiringReview, checks: readonly string[]): WiringReview {
    return { ...review, checks, checksConfirmed: false, powerMarker: null, returned: null };
  }

  /** Post-power evidence qualifies only for this node and only after the marker. */
  function returnQualifies(review: WiringReview, a: { seq: number; nodeId: string } | null): boolean {
    return !!a && review.powerMarker !== null && a.nodeId === review.nodeId && a.seq > review.powerMarker;
  }

  /** The plan-level checks a person confirms before power, derived from plan content. */
  function requiredChecks(plan: WiringPlan): Array<{ id: string; label: string }> {
    const checks = [{ id: "labels", label: "Every wire goes between the printed labels shown in this plan." }];
    const rails = new Set(plan.devices.map((d) => recipe(d.recipe_id).supply_rail));
    if (rails.has("3v3")) {
      const supplies = plan.devices.flatMap(d => d.resolved_terminals.flatMap(t => {
        if (!boardSupply(d, t)) return [];
        const v = terminalView(d, t);
        const labels = [v.label, ...v.printedAliases].join(" or ");
        return [`${deviceName(plan, d)} (${labels})`];
      }));
      const sensors = supplies.length ? ` Sensor side · ${supplies.join(", ")}.` : "";
      checks.push({ id: "no5v", label: BOARD_3V3 + "." + sensors });
    }
    for (const d of plan.devices) {
      for (const p of d.external_parts ?? []) checks.push({ id: `part:${d.instance_key}:${p.part_id}`, label: `The ${p.description} for ${deviceName(plan, d)} is in place.` });
    }
    if (plan.devices.some((d) => d.resolved_terminals.some((t) => t.target.kind === "not_connected"))) {
      checks.push({ id: "unconnected", label: "Terminals marked “leave unconnected” have nothing attached (where your module has them)." });
    }
    if (plan.shared_nets.some((n) => n.distribution_required)) checks.push({ id: "distribution", label: "Each shared connection point joins only the wires listed for it." });
    checks.push({ id: "loose", label: "No loose strands or bare wires touch each other." });
    return checks;
  }

  /** Review is valid only for this exact plan and node, and only when every gate was passed in order. */
  function reviewComplete(review: WiringReview | null, plan: WiringPlan, nodeId: string | null, requireContact = true): boolean {
    if (!review || review.fingerprint !== plan.plan_fingerprint || !nodeId || review.nodeId !== nodeId) return false;
    const tasks = wiringTasks(plan).map((t) => t.id);
    return review.prepared && review.oriented
      && (tasks.every((id) => review.done.includes(id)) || review.planWired === true)
      && requiredChecks(plan).every((c) => review.checks.includes(c.id))
      && review.checksConfirmed
      && (!requireContact || returnQualifies(review, review.returned));
  }

  /** A review for another plan or node is invalid: it must not carry over. */
  function reviewFor(review: WiringReview | null, plan: WiringPlan, nodeId: string | null): WiringReview {
    return review && review.fingerprint === plan.plan_fingerprint && review.nodeId === nodeId ? review : emptyReview(plan.plan_fingerprint, nodeId);
  }

  /** Connections whose board end differs between two plans (for the changed-plan notice). */
  function changedConnections(before: WiringPlan, after: WiringPlan): string[] {
    const ends = (p: WiringPlan) => new Map(p.devices.flatMap((d) => d.resolved_terminals.map((t) => [`${d.instance_key}:${t.terminal}`, boardLabelOf(t) ?? t.target.kind] as const)));
    const a = ends(before);
    const b = ends(after);
    return [...b.entries()].filter(([k, v]) => a.get(k) !== v).map(([k, v]) => `${k.split(":")[1]} of ${k.split("#")[0].replace(/_/g, " ")}: ${a.get(k) ?? "none"} → ${v}`);
  }

  /* ---------------- Guided progression (P3-OE4) ---------------- */

  /** Every connection is attested: one by one (guided) or as a whole (Full plan). */
  function connectionsComplete(review: WiringReview, plan: WiringPlan): boolean {
    return review.planWired === true || wiringTasks(plan).every((t) => review.done.includes(t.id));
  }

  /** "Connected": records the person's completion of one step. Nothing later depended on it yet. */
  function markConnected(review: WiringReview, id: string): WiringReview {
    return review.done.includes(id) ? review : { ...review, done: [...review.done, id] };
  }

  /**
   * Correcting an earlier step ("Not connected yet"): the step is open
   * again, and everything that relied on the wiring being complete (an
   * expert-path completion, the final check and its power-up evidence) no
   * longer counts.
   */
  function reopenConnection(review: WiringReview, id: string): WiringReview {
    return { ...review, done: review.done.filter((d) => d !== id), planWired: false, checks: [], checksConfirmed: false, powerMarker: null, returned: null };
  }

  /**
   * Expert path: the person found and made every connection of this plan
   * from Full plan. Requires the explicit power-off preparation; the final
   * check, power-up and a fresh announcement still follow. Individual
   * guided steps are not marked.
   */
  function wireFromPlan(review: WiringReview): WiringReview {
    if (!review.prepared) return review;
    return { ...review, oriented: true, planWired: true, checks: [], checksConfirmed: false, powerMarker: null, returned: null };
  }

  const partEnd = (plan: WiringPlan, e: NonNullable<PlannedDevice["external_parts"]>[number]["endpoints"][number]) => {
    if (e.kind === "sensor_terminal") {
      const label = boardLabelOf({ target: e.target } as ResolvedTerminal);
      return `${e.terminal}${label ? ` (the wire to ${label})` : ""}`;
    }
    const net = plan.shared_nets.find((n) => n.net_id === e.net_id);
    return net?.distribution_required ? `your shared ${e.board_labels[0]} point` : e.board_labels[0] ?? e.net_id;
  };

  /** Where an external part goes, from its resolved endpoints. */
  function partPlacement(plan: WiringPlan, part: NonNullable<PlannedDevice["external_parts"]>[number]): string {
    const [a, b] = part.endpoints;
    return a && b ? `Between ${partEnd(plan, a)} and ${partEnd(plan, b)}.` : part.placement_note;
  }

  /**
   * The concrete inspection the person attests, one item per plan-derived
   * check (`requiredChecks`, same ids), each named with its actual content:
   * the parts and their placement, the terminals left free, the shared
   * points and the supply rule of THIS plan.
   */
  function inspectionItems(plan: WiringPlan): InspectionItem[] {
    const connections = wiringTasks(plan).filter((t) => t.kind === "connect").length;
    return requiredChecks(plan).map((c): InspectionItem => {
      if (c.id === "labels") return { id: c.id, kind: "labels", title: "Every wire on its label", detail: `All ${connections} connections run between the labels in your plan.` };
      if (c.id === "no5v") return { id: c.id, kind: "supply", title: "Check the power connections", detail: c.label };
      if (c.id.startsWith("part:")) {
        const [, key, partId] = c.id.split(":");
        const device = plan.devices.find((d) => d.instance_key === key)!;
        const part = (device.external_parts ?? []).find((p) => p.part_id === partId)!;
        return { id: c.id, kind: "part", title: `${part.description} for the ${lowerFirst(deviceName(plan, device))}`, detail: partPlacement(plan, part) };
      }
      if (c.id === "unconnected") {
        const free = plan.devices
          .map((d) => ({ d, labels: d.resolved_terminals.filter((t) => t.target.kind === "not_connected").map((t) => t.terminal) }))
          .filter((x) => x.labels.length > 0)
          .map(({ d, labels }) => `${labels.length > 1 ? `${labels.slice(0, -1).join(", ")} and ${labels.at(-1)}` : labels[0]} on the ${lowerFirst(deviceName(plan, d))}`);
        return { id: c.id, kind: "unconnected", title: "Unused terminals stay free", detail: `Nothing on ${free.join("; ")}, where your module has them.` };
      }
      if (c.id === "distribution") {
        const nets = plan.shared_nets.filter((n) => n.distribution_required).map((n) => `${n.board_labels[0]} joins ${n.fanout} wires`);
        return { id: c.id, kind: "distribution", title: "Shared connection points", detail: `${nets.join("; ")}, each with one wire to the board.` };
      }
      return { id: c.id, kind: "loose", title: "No loose wires", detail: "No loose strands or bare wires touch each other." };
    });
  }

  /**
   * "Everything is checked": the person attests, in one deliberate action,
   * exactly the inspection items presented for this plan. Refused unless
   * the presented ids are precisely this plan's checks, the review belongs
   * to this plan, and preparation, orientation and every connection are
   * attested. Records each concrete claim (`checks`) and the explicit
   * finish; any power-up evidence from before no longer counts. It is the
   * person's testimony, not a verification by NodeGarden.
   */
  function attestInspection(review: WiringReview, plan: WiringPlan, presented: readonly string[]): WiringReview {
    const required = requiredChecks(plan).map((c) => c.id);
    if (review.fingerprint !== plan.plan_fingerprint) return review;
    if (!review.prepared || !review.oriented || !connectionsComplete(review, plan)) return review;
    if (presented.length !== required.length || !required.every((id) => presented.includes(id))) return review;
    return { ...review, checks: required, checksConfirmed: true, powerMarker: null, returned: null };
  }

  const planBoardArt = (plan: WiringPlan): ArtKind => boardArt(plan.board.board_profile_id);

  /**
   * What to gather, from the plan only: the board, each physical sensor
   * (copies counted), each external part the plan names, wires (no count or
   * connector type is assumed) and, where a rail has more wires than board
   * pins, a shared connection point as a FUNCTION (no product is implied).
   */
  function materials(plan: WiringPlan): Material[] {
    const pins = plan.board.display_name.match(/\s(\d+-pin)$/);
    const out: Material[] = [{ id: "board", kind: "board", art: planBoardArt(plan), name: pins ? plan.board.display_name.slice(0, pins.index) : plan.board.display_name, detail: pins ? pins[1] : "Your board", quantity: 1 }];
    const byRecipe = new Map<string, PlannedDevice[]>();
    for (const d of plan.devices) byRecipe.set(d.recipe_id, [...(byRecipe.get(d.recipe_id) ?? []), d]);
    for (const [rid, ds] of byRecipe) {
      const r = recipe(rid);
      out.push({ id: `sensor:${rid}`, kind: "sensor", art: recipeArt(rid), name: r.reference_hardware[0]?.model ?? ds[0].beginner_label, detail: ds[0].beginner_label, quantity: ds.length });
    }
    const parts = new Map<string, { description: string; for: string[]; n: number }>();
    for (const d of plan.devices) for (const p of d.external_parts ?? []) {
      const e = parts.get(p.description) ?? { description: p.description, for: [], n: 0 };
      parts.set(p.description, { ...e, for: [...new Set([...e.for, recipe(d.recipe_id).reference_hardware[0]?.model ?? d.beginner_label])], n: e.n + 1 });
    }
    for (const p of parts.values()) out.push({ id: `part:${p.description}`, kind: "part", art: /resistor/i.test(p.description) ? "part_resistor" : "sensor_generic", name: p.description, detail: `For the ${p.for.join(" and ")}`, quantity: p.n });
    out.push({ id: "wires", kind: "wires", art: "part_wires", name: "Connecting wires", detail: "Suited to your parts", quantity: 0 });
    const shared = plan.shared_nets.filter((n) => n.distribution_required);
    if (shared.length) out.push({ id: "shared", kind: "shared", art: "part_junction", name: "Shared connections", detail: `To join ${shared.map((n) => n.board_labels[0]).join(" and ")} wires`, quantity: 0 });
    return out;
  }

  /**
   * Orientation, per physical object: the board's labels this plan uses,
   * each sensor's terminals (printed aliases, optional ones, the ones that
   * stay free) and each external part. Semantic only: labels, never
   * positions (no qualified board geometry exists).
   */
  function orientationGroups(plan: WiringPlan): OrientGroup[] {
    const board: OrientGroup = {
      id: "board",
      art: planBoardArt(plan),
      name: plan.board.display_name,
      caption: "Printed next to the pins",
      terminals: boardLabels(plan).map((l) => ({ label: l, aliases: [], colours: [], optional: false, free: false, onModule: false, supply: l === "3V3" ? "3.3 V" : null })),
      notes: [],
    };
    const devices = plan.devices.map((d): OrientGroup => ({
      id: d.instance_key,
      art: sensorArt(d),
      name: deviceName(plan, d),
      caption: measuresOf(d).length > 1 ? `${d.display_name.replace(/ climate sensor$/, "")} · ${measuresOf(d).length} measurements` : d.display_name,
      terminals: d.resolved_terminals.map((t) => {
        const v = terminalView(d, t);
        return { label: v.label, aliases: [...v.printedAliases, ...v.otherNames], colours: v.wireColours, optional: v.optional, free: t.target.kind === "not_connected", onModule: t.target.kind === "module_local", supply: v.supply ? "3.3 V" : null };
      }),
      notes: [colourCaution(d), recipe(d.recipe_id).supply_rail === null ? powerNote(d) : null].filter((n): n is string => !!n),
    }));
    const parts = plan.devices.flatMap((d) => (d.external_parts ?? []).map((p): OrientGroup => ({
      id: `${d.instance_key}:part:${p.part_id}`,
      art: /resistor/i.test(p.description) ? "part_resistor" : "sensor_generic",
      name: p.description,
      caption: `For the ${lowerFirst(deviceName(plan, d))}`,
      terminals: [],
      notes: [partPlacement(plan, p)],
    })));
    return [board, ...devices, ...parts];
  }
  function taskGroups(plan: WiringPlan): TaskGroup[] {
    const tasks = wiringTasks(plan);
    const shared = tasks.filter((t) => t.kind === "distribution");
    const groups: TaskGroup[] = shared.length ? [{ id: "shared", name: "Shared connections", art: "part_junction", tasks: shared }] : [];
    for (const d of plan.devices) groups.push({ id: d.instance_key, name: deviceName(plan, d), art: sensorArt(d), tasks: tasks.filter((t) => t.kind !== "distribution" && t.device.instance_key === d.instance_key) });
    return groups;
  }

  /** The instruction heading of a step, from what the plan says it is. */
  function taskHeading(task: WiringTask): string {
    if (task.kind === "distribution") return `Make a shared ${task.net.board_labels[0]} point`;
    if (task.kind === "part") return /resistor/i.test(task.description) ? "Add the resistor" : `Add the ${task.description}`;
    const t = task.terminal;
    if (t.role === "power" || task.role === "power") return "Connect the power supply";
    if (t.role === "ground" || task.role === "ground") return "Connect the ground";
    if (t.role === "bus_clock") return "Connect the clock line";
    if (t.role === "bus_data") return "Connect the data line";
    if (t.target.kind === "gpio" && t.target.role === "adc_input") return "Connect the signal line";
    return "Connect the data line";
  }
  return { terminalView, powerNote, colourHint, colourCaution, measuresOf, boardLabelOf, sensorArt, recipeArt, deviceName, wiringTasks, deviceNotes, boardLabels, emptyReview, withChecks, returnQualifies, requiredChecks, reviewComplete, reviewFor, changedConnections, connectionsComplete, markConnected, reopenConnection, wireFromPlan, partPlacement, inspectionItems, attestInspection, planBoardArt, materials, orientationGroups, taskGroups, taskHeading };
}

export type WiringCatalog = ReturnType<typeof wiringCatalog>;

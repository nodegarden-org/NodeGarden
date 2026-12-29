/**
 * Presentation-only projection for the visual wiring guide.
 *
 * This module is deliberately boring: it copies resolved facts from one
 * WiringPlan into labels and groups that are convenient to render. It never
 * reads a recipe catalog, board capability catalog, config projection, or planner internals, and it
 * never creates a connection that is absent from the plan.
 */

import type {
  PartEndpoint,
  PlannedDevice,
  ResolvedExternalPart,
  ResolvedTerminal,
  SharedBus,
  SharedNet,
  TerminalTarget,
  WiringPlan,
} from "../../api/wiringPlan";

export type SensorVisualFamily =
  | "environment"
  | "water-probe"
  | "ph-interface"
  | "ec-budget"
  | "ec-bnc"
  | "light"
  | "soil"
  | "float"
  | "fallback";

export type VisualTerminal = {
  terminal: string;
  altLabels: string[];
  required: boolean;
  targetKind: TerminalTarget["kind"];
  targetLabel: string;
  technicalLabel: string | null;
  instruction: string;
  note: string | null;
};

export type VisualPart = {
  partId: string;
  description: string;
  required: boolean;
  placementNote: string;
  endpointLabels: string[];
  instruction: string;
};

export type VisualDevice = {
  instanceKey: string;
  deviceId: string;
  title: string;
  displayName: string;
  family: SensorVisualFamily;
  terminals: VisualTerminal[];
  parts: VisualPart[];
  measurementLabels: string[];
};

export type VisualSharedBus = {
  busId: string;
  lineLabels: [string, string];
  memberKeys: string[];
  memberNames: string[];
};

export type VisualSharedNet = {
  netId: string;
  kind: SharedNet["kind"];
  boardLabel: string;
  memberKeys: string[];
  members: { instanceKey: string; deviceName: string; terminal: string }[];
  fanout: number;
  distributionRequired: boolean;
};

export type VisualGuideModel = {
  plan: WiringPlan;
  board: {
    profileId: string;
    displayName: string;
    referenceLayout: string | null;
    connectedLabels: string[];
  };
  devices: VisualDevice[];
  buses: VisualSharedBus[];
  nets: VisualSharedNet[];
};

/** Recipe identity chooses recognisable artwork only; it never chooses wiring. */
export function sensorVisualFamily(device: PlannedDevice): SensorVisualFamily {
  if (device.device_type === "bme280" || device.device_type === "bmp280") return "environment";
  if (device.device_type === "ds18b20") return "water-probe";
  if (device.device_type === "analog_ph") return "ph-interface";
  if (device.recipe_id === "ec_budget_tds_analog_compatible") return "ec-budget";
  if (device.recipe_id === "ec_bnc_k1_analog_compatible") return "ec-bnc";
  if (device.device_type === "bh1750") return "light";
  if (device.device_type === "analog_soil") return "soil";
  if (device.device_type === "float_switch") return "float";
  return "fallback";
}

function primaryTarget(target: TerminalTarget): string {
  switch (target.kind) {
    case "gpio":
    case "shared_bus_line":
      return target.board_label;
    case "shared_net":
      return target.board_labels.join(" / ") || target.board_rail.toUpperCase();
    case "not_connected":
      return "Leave empty";
    case "module_local":
      return "Attach the probe here";
  }
}

function technicalTarget(target: TerminalTarget): string | null {
  switch (target.kind) {
    case "gpio":
      return `GPIO${target.gpio}`;
    case "shared_bus_line":
      return `GPIO${target.gpio} · shared ${target.line.toUpperCase()} line`;
    case "shared_net":
      return `${target.net_kind} connection · ${target.net_id}`;
    case "not_connected":
      return target.reason.replaceAll("_", " ");
    case "module_local":
      return target.reason.replaceAll("_", " ");
  }
}

function terminalInstruction(terminal: ResolvedTerminal): string {
  const target = primaryTarget(terminal.target);
  switch (terminal.target.kind) {
    case "not_connected":
      return `Leave ${terminal.terminal} unconnected.`;
    case "module_local":
      return `Attach the probe to ${terminal.terminal} on this module.`;
    default:
      return `Connect ${terminal.terminal} to ${target}.`;
  }
}

function visualTerminal(terminal: ResolvedTerminal): VisualTerminal {
  return {
    terminal: terminal.terminal,
    altLabels: [...terminal.alt_labels],
    required: terminal.required,
    targetKind: terminal.target.kind,
    targetLabel: primaryTarget(terminal.target),
    technicalLabel: technicalTarget(terminal.target),
    instruction: terminalInstruction(terminal),
    note: terminal.note,
  };
}

function endpointLabel(endpoint: PartEndpoint): string {
  if (endpoint.kind === "sensor_terminal") return endpoint.terminal;
  return endpoint.board_labels.join(" / ") || endpoint.board_rail.toUpperCase();
}

function visualPart(part: ResolvedExternalPart): VisualPart {
  const endpointLabels = part.endpoints.map(endpointLabel);
  return {
    partId: part.part_id,
    description: part.description,
    required: part.required,
    placementNote: part.placement_note,
    endpointLabels,
    instruction: `Add the ${part.description} between ${endpointLabels.join(" and ")}.`,
  };
}

function connectedBoardLabels(plan: WiringPlan): string[] {
  const labels = new Set<string>();
  for (const device of plan.devices) {
    for (const terminal of device.resolved_terminals) {
      const target = terminal.target;
      if (target.kind === "gpio" || target.kind === "shared_bus_line") labels.add(target.board_label);
      if (target.kind === "shared_net") target.board_labels.forEach((label) => labels.add(label));
    }
  }
  for (const net of plan.shared_nets) net.board_labels.forEach((label) => labels.add(label));
  return [...labels];
}

function visualBus(bus: SharedBus, names: ReadonlyMap<string, string>): VisualSharedBus {
  return {
    busId: bus.bus_id,
    lineLabels: [bus.lines.sda.board_label, bus.lines.scl.board_label],
    memberKeys: bus.members.map((member) => member.instance_key),
    memberNames: bus.members.map((member) => names.get(member.instance_key) ?? member.device_id),
  };
}

function visualNet(net: SharedNet, names: ReadonlyMap<string, string>): VisualSharedNet {
  return {
    netId: net.net_id,
    kind: net.kind,
    boardLabel: net.board_labels.join(" / ") || net.board_rail.toUpperCase(),
    memberKeys: net.members.map((member) => member.instance_key),
    members: net.members.map((member) => ({
      instanceKey: member.instance_key,
      deviceName: names.get(member.instance_key) ?? member.device_id,
      terminal: member.terminal,
    })),
    fanout: net.fanout,
    distributionRequired: net.distribution_required,
  };
}

/**
 * A name per device that a person can actually tell apart.
 *
 * A recipe's `beginner_label` names a KIND of thing — "Waterproof temperature
 * probe" — which is exactly right until someone owns six of them. Sixteen
 * DS18B20s fit a DevKit, and every card, every walkthrough step and every
 * entry in the shared-ground list then read identically, while each one is
 * telling the user to wire a different pin.
 *
 * So a label that appears more than once is numbered, in plan order. This is
 * PRESENTATION and nothing more: `instance_key` and `device_id` are untouched,
 * the numbering never reaches a config, and a device that is the only one of
 * its kind keeps its plain name rather than becoming "Light sensor 1".
 */
function displayTitles(plan: WiringPlan): Map<string, string> {
  const totals = new Map<string, number>();
  for (const device of plan.devices) {
    totals.set(device.beginner_label,
               (totals.get(device.beginner_label) ?? 0) + 1);
  }
  const seen = new Map<string, number>();
  const titles = new Map<string, string>();
  for (const device of plan.devices) {
    const label = device.beginner_label;
    if ((totals.get(label) ?? 0) < 2) {
      titles.set(device.instance_key, label);
      continue;
    }
    const index = (seen.get(label) ?? 0) + 1;
    seen.set(label, index);
    titles.set(device.instance_key, `${label} ${index}`);
  }
  return titles;
}

export function buildVisualGuideModel(plan: WiringPlan): VisualGuideModel {
  // One naming authority for the whole model: the cards, the walkthrough and
  // the shared-connection sentences all have to call a device the same thing,
  // or the list stops being usable as the diagram's fallback.
  const names = displayTitles(plan);
  return {
    plan,
    board: {
      profileId: plan.board.board_profile_id,
      displayName: plan.board.display_name,
      referenceLayout: plan.board.reference_layout,
      connectedLabels: connectedBoardLabels(plan),
    },
    devices: plan.devices.map((device) => ({
      instanceKey: device.instance_key,
      deviceId: device.device_id,
      title: names.get(device.instance_key) ?? device.beginner_label,
      displayName: device.display_name,
      family: sensorVisualFamily(device),
      terminals: device.resolved_terminals.map(visualTerminal),
      parts: device.external_parts.map(visualPart),
      measurementLabels: device.provides.map((entry) => entry.measurement.replaceAll("_", " ")),
    })),
    buses: plan.shared_buses.map((bus) => visualBus(bus, names)),
    nets: plan.shared_nets.map((net) => visualNet(net, names)),
  };
}

/** Device order is plan order: stable, physical, and unrelated to GPIO values. */
export function walkthroughDeviceKeys(model: VisualGuideModel): string[] {
  return model.devices.map((device) => device.instanceKey);
}

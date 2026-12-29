import type { GardenHealthResponse } from "../../api/gardenHealth";
import type { GardenListItem } from "../../api/types";
import type { AttentionItemPresentation, AttentionSummary, WelcomeGardenPresentation } from "../../design-system/product/types";
import { showcaseOrder } from "../../design-system/product/presentation";
import { isLiving, presentLiving } from "../../lib/livingAssessment";
import type { OverviewGardenModel } from "./dashboardModels";

// Only a matched topology can support a current, installation-wide statement.
export function coversGardens(health?: GardenHealthResponse, list?: GardenListItem[]) {
  if (!health || !isLiving(health.living) || !list || list.length !== health.gardens.length) return false;
  const ids = new Set(list.map(g => g.garden_id));
  return health.gardens.every(g => ids.delete(g.garden_id) && isLiving(g.living)) && ids.size === 0;
}

function welcomeTone(g: OverviewGardenModel, reconnecting: boolean): WelcomeGardenPresentation["tone"] {
  switch (g.state) {
    case "steady": return "calm";
    case "warning": return "attention";
    case "critical": return "critical";
    case "waiting":
    case "dormant": return "waiting";
    case "readings-unavailable":
      // P5's "unknown" headline specifically describes loss of contact.
      if (reconnecting || g.noContact) return "unknown";
      return g.readingsWithoutLimits ? "monitoring" : "unavailable";
  }
}

export function welcomeGarden(g: OverviewGardenModel, first: boolean, reconnecting = false): WelcomeGardenPresentation {
  const state = g.state === "steady" ? "ok" : g.state === "warning" ? "attention"
    : g.state === "critical" ? "critical" : "not_assessed";
  const reason = g.healthReason || "Assessment unavailable.";
  const tone = welcomeTone(g, reconnecting);
  return {
    id: g.gardenId, name: g.name, href: "/gardens/" + encodeURIComponent(g.gardenId),
    art: "garden_soil", assessment: { state, reason },
    tone,
    explanation: g.state === "dormant" ? "Add a node to this garden to start monitoring."
      : tone === "monitoring" ? "Readings are coming in. No limits configured yet."
      : [reason, g.completenessReason].filter(Boolean).join(" "),
    pills: [{ label: g.pill, state }, ...(g.alerts ? [{ label: g.alerts }] : []),
      ...(first && g.state === "steady" ? [{ label: "First reading received" }] : [])],
  };
}

// A reconnect changes what we can claim, not which garden is shown.
// Rank the actual Hub response while retaining the historical display state.
export function homeOrder(gardens: WelcomeGardenPresentation[], health: GardenHealthResponse) {
  const priorities = new Map(health.gardens.map(g => [g.garden_id, presentLiving(g.living)]));
  return showcaseOrder(gardens.map(garden => ({
    garden, assessment: priorities.get(garden.id) ?? garden.assessment,
  })));
}

// These are current garden findings, never a reconstruction from paginated events.
export function gardenAttention(health: GardenHealthResponse | undefined, current: boolean) {
  const items: AttentionItemPresentation[] = [];
  for (const g of health?.gardens ?? []) {
    const { state, reason, dataGap } = presentLiving(g.living);
    if (state !== "critical" && state !== "attention") continue;
    const { node_id, measurement_id } = g.living;
    const node = node_id && [...g.unassigned_nodes, ...g.systems.flatMap(s => s.nodes)]
      .find(n => n.node_id === node_id);
    const href = node && measurement_id
      ? "/nodes/" + encodeURIComponent(node.node_id) + "/readings?focus=" + encodeURIComponent(measurement_id)
      : "/gardens/" + encodeURIComponent(g.garden_id);
    items.push({
      id: g.garden_id, gardenId: g.garden_id, severity: state, status: current ? "active" : "last_known",
      title: g.name, reason, affected: [reason, dataGap].filter(Boolean).join(" "),
      context: [g.name, node && (node.name || node.node_id), node && measurement_id].filter(Boolean).join(" · "),
      timeLabel: "Assessment · " + health!.generated_at, evidenceHref: href,
    });
  }
  items.sort((a, b) => Number(b.severity === "critical") - Number(a.severity === "critical"));
  const first = items[0];
  const uncertain = !current || !health?.gardens.length || health.gardens.some(g => g.living.status === "neutral")
    || (!first && health.living.status !== "green");
  const summary: AttentionSummary = !current ? { state: "unknown", label: "Current assessment unconfirmed" }
    : first ? { state: first.severity, label: first.severity + " · " + first.title }
    : uncertain ? { state: "unknown", label: "Assessment incomplete" }
    : { state: "none", label: "No garden currently needs attention" };
  return { items, summary, uncertain };
}

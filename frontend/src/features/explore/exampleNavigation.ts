import { exampleHistory, gardens, nodes, systems } from "./exampleBook";

export type ExamplePage =
  | { kind: "home"; garden?: string }
  | { kind: "unavailable" }
  | { kind: "guard"; destination: "hub" | "start" }
  | { kind: "garden" | "system" | "node"; id: string; focus?: string; compare?: string;
      tab?: "overview" | "measurements" | "configuration"; period?: "1h" | "6h" | "24h";
      episode?: string; quantity?: string; action?: "1" }
  | { kind: "journal"; item?: string; query: URLSearchParams };

const unavailable = { kind: "unavailable" } as const;

export function targetsFor(kind: "garden" | "system" | "node", id: string) {
  return nodes.filter(n => (kind === "garden" ? n.garden : kind === "system" ? n.system : n.id) === id);
}

/** Fragment-only destinations within /explore. No generic return path or live redirects. */
export function examplePage(hash: string): ExamplePage {
  if (!hash || hash === "#" || hash === "#/") return { kind: "home" };
  if (!hash.startsWith("#/")) return unavailable;
  const [path, raw = ""] = hash.slice(1).split("?", 2);
  if (/^\/(start|setup|onboarding)(\/|$)/.test(path)) return { kind: "guard", destination: "start" };
  if (path === "/bootstrap" || path === "/welcome") return { kind: "guard", destination: "hub" };
  const q = new URLSearchParams(raw);
  if (["item", "tab", "period", "focus", "compare", "episode"].some(key => q.getAll(key).length > 1)) return unavailable;
  if (path === "/") {
    const garden = q.get("garden");
    return gardens.some(g => g.id === garden) ? { kind: "home", garden: garden! } : unavailable;
  }
  if (path === "/journal") {
    const item = q.get("item") ?? undefined;
    if (item !== undefined && !exampleHistory().some(row => row.item_id === item)) return unavailable;
    return { kind: "journal", item, query: q };
  }
  const match = /^\/(gardens|systems|nodes)\/([a-z0-9-]+)$/.exec(path);
  if (!match) return unavailable;
  const [, list, id] = match;
  const kind = list === "gardens" ? "garden" : list === "systems" ? "system" : "node";
  const objects = kind === "garden" ? gardens : kind === "system" ? systems : nodes;
  if (!objects.some(obj => obj.id === id)) return unavailable;
  const channels = targetsFor(kind, id).flatMap(n => n.channels);
  const focus = q.get("focus") ?? undefined;
  const compare = q.get("compare") ?? undefined;
  if (focus !== undefined && !channels.some(c => c.id === focus)) return unavailable;
  if (compare !== undefined && (!focus || focus === compare || !channels.some(c => c.id === compare))) return unavailable;
  const tab = q.get("tab") ?? undefined;
  if (tab !== undefined && tab !== "overview" && !(tab === "configuration" && kind === "node")
    && !(tab === "measurements" && channels.length)) return unavailable;
  const period = q.get("period") ?? undefined;
  if (period !== undefined && period !== "1h" && period !== "6h" && period !== "24h") return unavailable;
  const episode = q.get("episode");
  if (episode !== null && (kind !== "node" || compare || !exampleHistory().some(row =>
    row.item_type === "alert" && row.item_id === episode && row.context.node?.entity_id === id
      && row.alert_episode.measurement_id === focus))) return unavailable;
  const quantity = q.get("quantity");
  return { kind, id, focus, compare, ...(tab && { tab }), ...(period && { period }),
    ...(episode && { episode }), ...(quantity && { quantity }), ...(q.get("action") === "1" && { action: "1" }) };
}

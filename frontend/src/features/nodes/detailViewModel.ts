import { presentLiving, type LivingAssessment } from "../../lib/livingAssessment";
import type { NodeTabId } from "./nodeDetailModel";

/** Keep the Hub's reason, any accompanying gap and the actual previous
 * verdict together when the current result cannot be confirmed. */
export function objectAssessment(living: LivingAssessment | undefined, current: boolean) {
  const view = presentLiving(living, current);
  const reason = [view.historical && view.label, view.reason, view.dataGap, view.alerts].filter(Boolean).join(" · ");
  return { state: view.state, reason };
}

/** Keep the range and filters when opening a summary. Never carry an
 * earlier comparison into a fresh single-channel Focus. */
export function readingsHref(path: string, search: string, focus: string, node: boolean) {
  const params = new URLSearchParams(search);
  params.delete("compare");
  if (params.has("episode")) {
    params.delete("episode");
    params.delete("date");
  }
  if (node) params.delete("tab");
  else params.set("tab", "readings");
  params.set("focus", focus);
  return `${path}${node ? "/readings" : ""}?${params}`;
}

export type NodeView = NodeTabId | "overview";

/** Before Overview, the base path was also the readings route. */
export function nodeView(pathname: string, search: string, nodeId: string): NodeView {
  const slug = pathname.slice(`/nodes/${encodeURIComponent(nodeId)}/`.length).split("/")[0];
  if (slug === "camera" || slug === "config" || slug === "node-info" || slug === "readings") return slug;
  const params = new URLSearchParams(search);
  if (params.get("tab") === "overview") return "overview";
  return ["focus", "compare", "quantity", "action", "range"].some(key => params.has(key)) ? "readings" : "overview";
}

export function nodeDestination(nodeId: string, tab: NodeView, search: string) {
  const params = new URLSearchParams(search);
  params.delete("tab");
  if (tab === "overview" && params.size) params.set("tab", "overview");
  return {
    pathname: `/nodes/${encodeURIComponent(nodeId)}${tab === "overview" ? "" : "/" + tab}`,
    search: params.toString(),
  };
}

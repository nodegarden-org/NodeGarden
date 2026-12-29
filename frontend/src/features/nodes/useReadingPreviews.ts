import { useEffect, useRef } from "react";
import { useSensorHistory } from "../../hooks/useSensorData";
import { numericHistoryApplies } from "./nodeDetailPresentation";
import { channelHistory } from "./measurementHistory";
import type { Channel } from "./measurementBoard";

export function historyIdentity({ inventory, item }: Channel) {
  return [inventory.node_id, inventory.registration_id, inventory.applied_version, item.measurement_id, item.unit];
}

/** Overview summaries and the Measurements grid share a single short
 * preview request. Only Focus and Compare load a full history. */
export function useReadingPreviews(rows: Channel[], now: Date, enabled: boolean) {
  const latestEvent = useRef<Date | null>(null);
  function trendWindow(end: Date) {
    return { start: new Date(end.getTime() - 6 * 3600_000).toISOString(), end: end.toISOString() };
  }

  const numeric = rows.filter(c => numericHistoryApplies(c.item) && c.node.config?.applied_version === c.inventory.applied_version);
  const trends = useSensorHistory({
    nodeId: [...new Set(numeric.map(c => c.node.node_id))].join(","),
    measurementId: [...new Set(numeric.map(c => c.item.measurement_id))].join(","),
    resolution: "15m", ...trendWindow(now),
  }, {
    enabled: enabled && numeric.length > 0, identity: JSON.stringify(numeric.map(historyIdentity)),
    window: () => trendWindow(latestEvent.current && latestEvent.current > now ? latestEvent.current : now),
  });
  // A multi-node preview uses a composite query key. Single-node
  // invalidations already cover Focus and both sides of Compare.
  const previewTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const previewIds = new Set(numeric.map(channel => channel.node.node_id));
  const previewKey = enabled && previewIds.size > 1 ? [...previewIds].join(",") : "";
  useEffect(() => () => {
    clearTimeout(previewTimer.current);
    previewTimer.current = undefined;
  }, [previewKey]);
  function received(id: string) {
    latestEvent.current = new Date();
    if (!previewKey || !previewIds.has(id) || previewTimer.current !== undefined) return;
    previewTimer.current = setTimeout(() => {
      previewTimer.current = undefined;
      void trends.refetch({ cancelRefetch: false });
    }, 1000);
  }
  function preview(channel: Channel) {
    return enabled && trends.isSuccess && numericHistoryApplies(channel.item)
      ? channelHistory(trends.data.response, channel, trends.data.window, "6h · 15 min") : undefined;
  }
  return { preview, trends, latestEvent, received };
}

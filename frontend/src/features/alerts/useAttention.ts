import { useContext, useEffect, useMemo, useSyncExternalStore } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getAttentionWindow } from "../../api/alerts";
import { alertKeys } from "../../hooks/useAlerts";
import { GARDEN_HEALTH_REFETCH_INTERVAL_MS, useGardenHealth } from "../../hooks/useGardenHealth";
import { gardenKeys, useGardens } from "../../hooks/useGardens";
import { livingCurrent, useLivingCurrent } from "../../hooks/useLivingCurrent";
import { nodeKeys } from "../../hooks/useNodes";
import { getNodes } from "../../api/nodes";
import { WSContext } from "../../providers/WebSocketContext";
import { coversGardens, gardenAttention } from "../dashboard/homePresentation";
import { attentionView } from "./attentionModel";

export function useAttention(open: boolean) {
  const connection = useContext(WSContext);
  const online = connection?.status === "connected";
  const client = useQueryClient();
  const health = useGardenHealth();
  const gardens = useGardens();
  const nodes = useQuery({
    queryKey: nodeKeys.list(), queryFn: () => getNodes(), enabled: open && online, retry: false,
  });
  const episodes = useQuery({
    queryKey: alertKeys.attention(), queryFn: ({ signal }) => getAttentionWindow(signal),
    enabled: open && online, staleTime: 0, retry: false,
    refetchInterval: open && online ? GARDEN_HEALTH_REFETCH_INTERVAL_MS : false,
  });
  // Debounced invalidations revoke authority immediately, including while
  // the previous request is being cancelled. Keep cached evidence readable.
  const invalid = () => client.getQueryState(alertKeys.attention())?.isInvalidated ?? false;
  const invalidTopology = () => [nodeKeys.list(), gardenKeys.list()].some(key => client.getQueryState(key)?.isInvalidated);
  const subscribe = client.getQueryCache().subscribe;
  const pending = useSyncExternalStore(subscribe, invalid, invalid);
  const updating = useSyncExternalStore(subscribe, invalidTopology, invalidTopology);
  const current = useLivingCurrent(health, gardens) && coversGardens(health.data, gardens.data?.items);
  const fresh = online && !pending && livingCurrent(connection.status, connection.reconnectedAt, [episodes]);
  const verified = online && !updating && livingCurrent(connection.status, connection.reconnectedAt, [nodes, gardens]);
  const revision = episodes.data?.attention_revision;
  const mismatch = revision && health.data?.attention_revision && revision !== health.data.attention_revision;
  // Concurrent snapshot changes can cross a pair of reads. Only reconcile
  // once per mismatch, leaving repeated failures to the regular interval.
  const { refetch: refreshHealth } = health;
  const { refetch: refreshWindow } = episodes;
  const reconcile = Boolean(open && fresh && current && mismatch);
  useEffect(() => {
    if (!reconcile) return;
    void refreshHealth();
    void refreshWindow();
  }, [reconcile, refreshHealth, refreshWindow]);
  const assessment = current ? health.data : undefined;
  const view = useMemo(() => open ? attentionView(episodes.data, assessment, online, fresh,
    verified ? { gardens: gardens.data?.items, nodes: nodes.data?.items } : undefined) : undefined,
  [open, episodes.data, assessment, online, fresh, verified, gardens.data, nodes.data]);
  const { summary } = gardenAttention(health.data, current);
  if (summary.state === "none" && open && (!view?.activeComplete || !revision || mismatch || !health.data?.attention_revision)) {
    summary.state = "unknown";
    summary.label = "Current attention unconfirmed";
  }
  // Opening must not briefly certify a cached empty list, even after a
  // missed WS event. Enabling the query starts exactly one new window GET.
  function prepareOpen() {
    const queryKey = alertKeys.attention();
    void client.cancelQueries({ queryKey });
    void client.invalidateQueries({ queryKey, refetchType: "none" });
  }
  return { summary, view, prepareOpen };
}

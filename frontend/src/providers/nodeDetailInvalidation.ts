import type { Query, QueryClient, QueryKey } from "@tanstack/react-query";

function objectNodeId(value: unknown): string | null {
  if (!value || typeof value !== "object") return null;
  const candidate = value as Record<string, unknown>;
  return typeof candidate.nodeId === "string" ? candidate.nodeId : null;
}

export function isNodeScopedQueryKey(queryKey: QueryKey, nodeId: string): boolean {
  return nodeIdFromQueryKey(queryKey) === nodeId;
}

export function nodeIdFromQueryKey(queryKey: QueryKey): string | null {
  const [family, second, third, fourth] = queryKey;
  if (family === "nodes" && second === "detail" && typeof third === "string") return third;
  if (
    ["commands", "nodeEvents", "nodeHistory", "nodeConfigState", "nodeConfigRevisions", "camera", "analogScaling"].includes(String(family))
    && typeof second === "string"
  ) return second;
  if (family === "calibration" && (second === "activeSession" || second === "history") && typeof third === "string") return third;
  if (family === "sensors" && second === "history" && typeof third === "string") return third;
  if (family === "sensors" && second === "latest") return objectNodeId(third);
  if (family === "alerts") return objectNodeId(third) ?? objectNodeId(fourth);
  return null;
}

function nodePredicate(nodeId: string, activeOnly: boolean) {
  return (query: Query) => (
    (!activeOnly || query.getObserversCount() > 0)
    && isNodeScopedQueryKey(query.queryKey, nodeId)
  );
}

export function invalidateNodeDetail(
  queryClient: QueryClient,
  nodeId: string,
  options: { activeOnly?: boolean } = {},
) {
  return queryClient.invalidateQueries({
    predicate: nodePredicate(nodeId, options.activeOnly ?? false),
  });
}

export function removeNodeDetailQueries(queryClient: QueryClient, nodeId: string): void {
  queryClient.removeQueries({ predicate: nodePredicate(nodeId, false) });
}

export function invalidateActiveNodeDetailQueries(queryClient: QueryClient) {
  return queryClient.invalidateQueries({
    predicate: (query) => query.getObserversCount() > 0 && nodeIdFromQueryKey(query.queryKey) !== null,
  });
}

export function activeNodeIdsFromChannels(channels: Iterable<[string, number]>): string[] {
  const ids = new Set<string>();
  for (const [channel, count] of channels) {
    if (count <= 0) continue;
    const match = /^(?:data|commands|camera|calibration):(.+)$/.exec(channel);
    if (match?.[1]) ids.add(match[1]);
  }
  return [...ids];
}

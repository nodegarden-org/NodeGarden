import type { ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { StateNotice } from "../../design-system/primitives/StateNotice";
import { useJournalItems } from "../../hooks/useJournal";
import { boardChannels, type BoardSource } from "../nodes/measurementBoard";
import { EpisodePanel } from "./EpisodePanel";
import { episodeEvidence, validDay } from "./journalLinks";

export { EpisodePanel };

// No current-channel Focus (including its history queries) until the day,
// episode, route and applied inventory have been verified together.
export function JournalEvidence({ params, source, inventoryReady, children }: {
  params: URLSearchParams; source: BoardSource; inventoryReady: boolean; children: ReactNode;
}) {
  const { key } = useLocation();
  const day = params.get("date") ?? "";
  const id = params.get("episode") ?? "";
  const focus = params.get("focus") ?? "";
  const registration = params.get("registration");
  const valid = validDay(day) && !!id && !!focus && !params.has("compare") &&
    ["date", "episode", "focus", "registration"].every(key => params.getAll(key).length <= 1) &&
    (registration === null || registration === source.node.registration_id);
  const query = useJournalItems({ dateFrom: day, dateTo: day, eventType: "alerts" }, valid);
  if (valid && !query.isPaused && !query.isFetchedAfterMount) {
    return <StateNotice kind="loading" title="Checking measurement evidence…" />;
  }
  const channel = boardChannels({ kind: "node", id: source.node.node_id }, [source]).channels.get(focus);
  const evidence = valid && inventoryReady && channel && query.isSuccess && !query.isPaused &&
    episodeEvidence(query.data, day, id, channel);
  if (!evidence) return <StateNotice kind="unavailable" title="Measurement evidence unavailable">
    The episode and its original channel could not be verified. Return to Journal to review the record.
  </StateNotice>;
  return <>
    <EpisodePanel key={key} {...evidence} />
    {children}
  </>;
}

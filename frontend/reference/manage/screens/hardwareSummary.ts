/** The Hardware header's Fleet answer for the Firmware view (P4.2-OE2); see ./HardwareHeader.tsx. */
import { useEffect, useMemo } from "react";
import type { FleetResponse } from "../../../src/api/fleet";
import type { HubState } from "../../first/hub";
import { manageHub, useManageHub } from "../hub";
import { signatures } from "../model/fleet";
import { memory } from "./memory";

/**
 * The Firmware view's Fleet answer: requested when the view opens and
 * whenever something the answer depends on changes, with the Nodes view's
 * own attention filter (so its list stays as the person left it).
 */
export function useHardwareSummary(state: HubState): { counts?: FleetResponse["counts"]; historical: boolean } {
  const m = useManageHub();
  const relevance = useMemo(() => JSON.stringify([state.connectivity, [...signatures(state)]]), [state]);
  useEffect(() => {
    manageHub.request(memory.attention);
  }, [relevance, m.evidence, m.scenario]);
  const answer = m.fleet.last;
  return { counts: answer?.response.counts, historical: !!answer && m.fleet.status === "failed" };
}

import { useMutation, useQuery } from "@tanstack/react-query";
import { nodeDetailKeys } from "../../../hooks/nodeDetailKeys";
import { getNode } from "../../../api/nodes";
import { getCurrentWiringPlan } from "../../../api/wiringPlan";
import { freshContact, powerMarker } from "./setupPlan";
import type { Draft } from "./context";
import type { WiringReview } from "./wiringCatalog";

/** Both timestamps come from the Hub. The client clock, earlier samples
 * and the operator's own statement cannot establish renewed contact. */
export function useReturnEvidence(draft:Draft, review:WiringReview, setReview:(r:WiringReview)=>void, live:boolean) {
  const {node, nodeId} = draft;
  const marker = useMutation({
    retry: false, networkMode: "always",
    mutationFn: async () => {
      const time = powerMarker(draft, await getCurrentWiringPlan(nodeId));
      if (time === null) throw new Error("The hub could not confirm the original revision.");
      return time;
    },
  });
  const since = review.powerMarker;
  const contact = useQuery({
    queryKey: nodeDetailKeys.node(nodeId),
    queryFn: () => getNode(nodeId),
    // Keep reading after a failed probe. That failure can itself make
    // `live` false in the parent observing this same query.
    enabled: since !== null && !review.returned,
    refetchInterval: 3000, retry: false,
  });
  const returned = review.returned ?? freshContact(node, contact.data, since);
  return {
    restore: () => marker.mutate(undefined,{onSuccess:time=>setReview({...review,powerMarker:time,returned:null})}),
    returned, busy:marker.isPending, error:marker.error?.message,
    hubUp:live && !contact.isError && !marker.isPending && !marker.isError,
  };
}

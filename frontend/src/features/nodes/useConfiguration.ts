import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiClientError } from "../../api/client";
import type { ConfigRevision, NodeActionAvailabilityMap, NodeSnapshot } from "../../api/nodeDetail";
import { getConfigurationDetail, pushConfig, validateConfig, type ConfigPayload } from "../../api/nodeConfig";
import { nodeDetailKeys } from "../../hooks/nodeDetailKeys";
import { useNodeLivingCurrent } from "../../hooks/useLivingCurrent";
import { firmwareKeys } from "../../hooks/useFirmware";
import { fleetKeys } from "../../hooks/fleetKeys";
import { configPhase, equivalent, mayChange, type ConfigReceipt } from "./configurationModel";

export function useConfiguration(node: NodeSnapshot, revision: ConfigRevision | null, actions: NodeActionAvailabilityMap | null, current: boolean) {
  const { node_id: id, registration_id: registration } = node;
  const client = useQueryClient();
  const [receipt, remember] = useState<ConfigReceipt>();
  const [feedback, report] = useState("");
  const [busy, setBusy] = useState(false);
  const sending = useRef(false);
  const read = useQuery({
    queryKey: [...nodeDetailKeys.config(id), "configuration", registration],
    queryFn: ({ signal }) => getConfigurationDetail(id, signal),
    staleTime: 0, retry: false, refetchOnWindowFocus: true,
    refetchInterval: q => q.state.data?.sync_status.startsWith("pending") ? 3_000 : 30_000,
  });
  const fresh = useNodeLivingCurrent(id, read);
  const live = fresh && current && read.isFetchedAfterMount;
  const state = read.data?.registration_id === registration ? read.data : null;
  const phase = configPhase(node, revision, state, live, receipt);
  const allowed = live && !busy && !!actions && mayChange(phase,actions);
  const base = [registration, state?.applied_version, state?.desired_version].join("/");
  // A polled answer can precede the snapshot event, including after a lost
  // acknowledgement. Reconcile once for each changed revision/status pair.
  const mismatch = !!state && (state.applied_version !== node.config?.applied_version ||
    state.desired_version !== node.config?.desired_version || state.sync_status !== node.config?.sync_status);
  useEffect(() => {
    if (mismatch || (read.data && read.data.registration_id !== registration)) {
      void client.invalidateQueries({queryKey: nodeDetailKeys.node(id)});
      void client.invalidateQueries({queryKey: nodeDetailKeys.configRevisions(id)});
    }
  }, [client,id,mismatch,registration,read.data]);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  async function save(section: ConfigReceipt["section"], captured: string, draft: ConfigPayload) {
    if (captured !== base || sending.current || !allowed || !state || !revision || !actions) return false;
    sending.current = true;
    setBusy(true);
    report("");
    const payload: ConfigPayload = { ...draft, edit: {
      registration_id: registration, applied_version: revision.config_version, desired_version: state.desired_version, section,
    } };
    let submitted = false;
    try {
      const validation = await validateConfig(id, payload);
      if (!validation.valid || !validation.normalized) {
        report(validation.errors.map(error => error.message).join(" ") || "The hub could not validate these settings.");
        return false;
      }
      if (!mounted.current || !navigator.onLine || client.getQueryData<NodeSnapshot>(nodeDetailKeys.node(id))?.registration_id !== registration) return false;
      submitted = true;
      const result = await pushConfig(id,payload);
      if (!result.command || result.registration_id !== registration || result.desired_version <= (state.desired_version ?? 0)
          || !equivalent(result.desired_config,validation.normalized)) {
        report("No new command was confirmed. Check the requested settings on the hub.");
        return true;
      }
      remember({ commandId:result.command.command_id, section, registration, version:result.desired_version,
        expected: result.desired_config, queued: actions.config_push.availability === "queued_until_contact" ?
          actions.config_push.reason_message || "Waiting for the node to make contact." : null });
      return true;
    } catch (e) {
      const refused = e instanceof ApiClientError && e.status !== null && e.status < 500;
      report(refused ? e.fieldErrors.map(f=>f.message).join(" ") || e.message : submitted ?
        "No answer from the hub. Checking the saved configuration. Nothing is sent again automatically." : "The hub could not validate these settings.");
      return submitted && !refused;
    } finally {
      await Promise.all([nodeDetailKeys.node(id), nodeDetailKeys.config(id), nodeDetailKeys.configRevisions(id),
        nodeDetailKeys.commands(id), fleetKeys.all, firmwareKeys.all].map(queryKey=>client.invalidateQueries({queryKey})));
      sending.current = false;
      setBusy(false);
    }
  }
  return { phase, live, state, allowed, receipt, base, feedback, busy, save, read };
}
export type ConfigSession = ReturnType<typeof useConfiguration>;

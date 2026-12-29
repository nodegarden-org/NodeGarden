import { scopeMembers } from "./gardenDetailModel";
import { useCallback, useLayoutEffect, useState } from "react";
import type { GardenDetail, GardenNodeSummary } from "../../api/types";
import { useNodeDetailState } from "../../hooks/useNodeDetail";
import { useChannel } from "../../providers/useWebSocket";
import { OverviewReadings } from "../nodes/DetailViews";
import { ReadingsBoard } from "../nodes/ReadingsTab";
import type { BoardSource } from "../nodes/measurementBoard";

type Evidence = { source?: BoardSource; pending: boolean };

/** Mount the regular Node reads once per provisioned member. This keeps
 * registration checks, applied revisions, retries and reconnect handling
 * identical to Node Detail. Nothing is written to a second query cache. */
function Member({ member, gardenId, report }: {
  member: GardenNodeSummary;
  gardenId: string;
  report: (id: string, value?: Evidence) => void;
}) {
  const id = member.node_id;
  const { snapshot, inventory, appliedConfig, assessment, registrationChanged, livingCurrent } = useNodeDetailState(id);
  useChannel(`data:${id}`);
  const node = snapshot.data;
  const readings = inventory.data;
  const config = appliedConfig.data;
  const pending = !node ? snapshot.isPending : node.provisioning_state === "provisioned" &&
    (inventory.isPending || assessment.isPending || (node.config?.applied_revision_status === "known" && appliedConfig.isPending));
  useLayoutEffect(() => {
    const source = node?.node_id === id && node.garden_id === gardenId && node.system_id === member.system_id
      && node.provisioning_state === "provisioned" && !registrationChanged && readings?.node_id === id
      && !!node.registration_id && node.registration_id === readings.registration_id
      && readings.coverage.status === "known"
      ? { node, inventory: readings, config, current: livingCurrent } : undefined;
    report(id, { source, pending });
    return () => report(id);
  }, [id, gardenId, member.system_id, node, registrationChanged, readings, config, livingCurrent, pending, report]);
  return null;
}

export function ScopeReadings({ garden, systemId, overview = false }: {
  garden: GardenDetail;
  systemId?: string;
  overview?: boolean;
}) {
  const scope = systemId === undefined
    ? { kind: "garden" as const, id: garden.garden_id }
    : { kind: "system" as const, id: systemId };
  const members = scopeMembers(garden, systemId);
  const [evidence, setEvidence] = useState(() => new Map<string, Evidence>());
  const report = useCallback((id: string, next?: Evidence) => {
    setEvidence(previous => {
      const result = new Map(previous);
      if (next) result.set(id, next);
      else result.delete(id);
      return result;
    });
  }, []);
  const sources = members.flatMap(member => evidence.get(member.node_id)?.source ?? []);
  const loading = members.some(member => evidence.get(member.node_id)?.pending ?? true);
  const missing = members.filter(member => !evidence.get(member.node_id)?.source);
  return (
    <>
      {members.map(member => <Member key={member.node_id} member={member} gardenId={garden.garden_id} report={report} />)}
      {loading && <p role="status" className="ngds-helper">Loading measurements…</p>}
      {!loading && missing.length > 0 && (
        <p role="status" className="ngds-helper">Measurements unavailable for {missing.map(m => m.name || m.node_id).join(", ")}.</p>
      )}
      {(!loading || sources.length === members.length) && (
        overview ? <OverviewReadings scope={scope} sources={sources} /> :
          <ReadingsBoard scope={scope} sources={sources} />
      )}
    </>
  );
}

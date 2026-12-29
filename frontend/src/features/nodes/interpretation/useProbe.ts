import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { ApiClientError } from "../../../api/client";
import {
  abortCalibration, captureProbe, getCalibrationRecord, getProbeEvidence,
  invalidateCalibration, saveCalibration, startProbe, type ProbeEvidence,
} from "../../../api/calibration";
import type { MeasurementInventoryItem, NodeSnapshot } from "../../../api/nodeDetail";
import { useChannelEvent } from "../../../providers/useWebSocket";
import { useNodeLivingCurrent } from "../../../hooks/useLivingCurrent";
import { nodeDetailKeys as keys } from "../../../hooks/nodeDetailKeys";
import { outcome, owns, validateCapture, type Candidate, type Observation, type Target } from "./livingModel";

export type Context = {
  node: NodeSnapshot;
  target: Target;
  item: MeasurementInventoryItem;
  live: boolean;
  reason: string | null;
};

type Request = "start" | "capture" | "abort" | "save" | "invalidate";
type Evidence = { session: ProbeEvidence; expires: number } | null;

export function useProbe({ node, target, item, live, reason }: Context) {
  const id = target.node;
  const client = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [request, setRequest] = useState<{ kind: Request }>();
  const [lost, setLost] = useState<Request>();
  const [notice, setNotice] = useState<string>();
  const [was, setWas] = useState<string>();
  const [saved, remember] = useState<Candidate>();
  const [invalidated, setInvalidated] = useState(false);
  const [revoked, revoke] = useState(false);
  const mounted = useRef(true);
  const busy = useRef(false);
  const workflow = item.calibration_workflow;
  const expected = was ?? (workflow?.state === "calibrating" ? workflow.session_id : null);
  const key = [...keys.calibration(id), target.generation, target.revision, "evidence"];
  const answer = useQuery({
    queryKey: key,
    queryFn: async ({ signal }): Promise<Evidence> => {
      const started = Date.now();
      try {
        const session = await getProbeEvidence(id, signal);
        return { session, expires: started + session.valid_for_ms };
      } catch (err) {
        if (err instanceof ApiClientError && err.status === 404) return null;
        throw err;
      }
    },
    staleTime: 0, retry: false,
    refetchInterval: q => q.state.data || expected ? 1_000 : false,
  });
  const session = answer.data?.session;
  const matches = session && owns(target,session) && session.applied_version === target.revision
    && session.registration_id === target.generation && workflow?.state === "calibrating"
    && workflow.session_id === session.session_id && expected === session.session_id;
  const legacy = !!session && owns(target,session) && session.applied_version === null &&
    session.registration_id === target.generation && expected === session.session_id;
  const ready = useNodeLivingCurrent(id,answer);
  const online = live && ready && answer.isFetchedAfterMount;
  const active = item.active_calibration ?? undefined;
  const pendingId = workflow?.candidate_calibration_id;
  const selected = params.get("candidate");
  const candidateId = saved?.saved.calibration_id ?? (selected && /^[a-zA-Z0-9_-]+$/.test(selected) ? selected : pendingId);
  const details = (recordId: string | null | undefined) => ({
    queryKey: [...keys.calibrationRecord(id,recordId ?? ""),target.generation],
    queryFn: () => getCalibrationRecord(id, recordId!),
    retry: false, enabled: !!recordId, staleTime: 0,
  });
  const previous = useQuery(details(active?.calibration_id));
  const next = useQuery({ ...details(candidateId), refetchInterval: q => q.state.data?.status === "pending_apply" ? 2500 : false });
  const record = next.data;
  const sessionId = saved?.session ?? params.get("session") ?? workflow?.session_id;
  const candidate = saved ?? (record && candidateId && sessionId && record.calibration_id === candidateId
    ? { ...target, session: sessionId, saved: { ...record, status: "pending_apply", command: { command_id: "", delivery_status: "" } } }
    : undefined);
  const result = candidate && online && next.isSuccess && next.isFetchedAfterMount &&
    (record?.session_context?.applied_version === target.revision ||
      (record?.session_context?.applied_version == null && record?.status === "pending_apply" && pendingId === candidateId))
    ? outcome(target,candidate,record,active?.calibration_id) : candidateId ? "unknown" : undefined;

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  useEffect(() => {
    if (!answer.data?.expires || !session?.stable_window) return;
    const timer = window.setTimeout(() => revoke(true), Math.max(0, answer.data.expires - Date.now()));
    return () => window.clearTimeout(timer);
  }, [answer.data?.expires, session?.stable_window]);
  const [last, update] = useState(answer.dataUpdatedAt);
  if (last !== answer.dataUpdatedAt) {
    update(answer.dataUpdatedAt);
    revoke(false);
  }
  // The legacy stability event carries no session identity. It can
  // withdraw permission immediately, but only a fresh GET can grant it.
  useChannelEvent("calibration:" + id, "calibration_stability", event => {
    if (event.node_id !== id || !session) return;
    if (event.is_stable !== true) {
      revoke(true);
      void client.cancelQueries({ queryKey: key });
    }
    void answer.refetch();
  });
  useEffect(() => {
    if (!candidateId || result === "confirmed" || result === "invalid") return;
    const timer = window.setInterval(() => { void client.invalidateQueries({ queryKey: keys.node(id) }); }, 3000);
    return () => window.clearInterval(timer);
  }, [candidateId, client, id, result]);

  const interrupted = !!(session && !matches);
  const ended = !!expected && !session && online && !candidateId && !request;
  const observation: Observation | undefined = session && matches && online && !revoked && !lost ? {
    ...target, history: session.signal_samples ?? [], index: session.reference_points.length, samples: session.samples_received,
    session: session.session_id, stableWindow: session.valid_for_ms > 0 ? session.stable_window : null,
  } : undefined;

  async function check() {
    await Promise.all([answer.refetch(), ...(candidateId ? [next.refetch()] : []),
      ...[keys.node(id),keys.calibrationHistory(id),keys.commands(id)].map(queryKey=>client.invalidateQueries({ queryKey }))]);
    if (mounted.current) { setLost(undefined); setNotice(undefined); }
  }
  function dismiss() {
    setWas(undefined);
    setLost(undefined);
    remember(undefined);
    setInvalidated(false);
    setNotice(undefined);
    if (params.has("candidate")) {
      const clean = new URLSearchParams(params);
      clean.delete("candidate");
      clean.delete("session");
      setParams(clean, {replace:true});
    }
  }
  async function send(kind: Request, input = "") {
    if (busy.current || !online || lost || !navigator.onLine || (reason && !["abort","invalidate"].includes(kind))) return;
    if (kind !== "start" && kind !== "invalidate" && !matches && !(kind === "abort" && legacy)) return;
    if (kind === "start" && (session || workflow || candidateId)) return;
    busy.current = true;
    setRequest({ kind });
    setNotice(undefined);
    try {
      if (kind === "start") {
        const started = await startProbe(id,target.device,{
          expected_registration_id: target.generation, expected_applied_version: target.revision,
        });
        if (mounted.current) setWas(started.session_id);
      } else if (kind === "capture" && session) {
        const {enabled,value} = validateCapture(target,session,observation,input,false);
        if (!enabled || !value.ok || !answer.data || answer.data.expires <= Date.now() ||
          client.getQueryData(key) !== answer.data) return;
        revoke(true);
        await captureProbe(id,session,value.canonical);
      } else if (kind === "save" && session && session.reference_points.length === 2) {
        const record = await saveCalibration(id,session.session_id);
        if (mounted.current) {
          remember({ ...target, session: session.session_id, saved: record });
          setParams({ registration:target.generation, revision:String(target.revision),
            candidate:record.calibration_id, session:session.session_id },{replace:true});
        }
      } else if (kind === "abort" && session) {
        await abortCalibration(id,session.session_id);
        if (mounted.current) dismiss();
      } else if (kind === "invalidate" && candidateId && result === "pending") {
        const response = await invalidateCalibration(id,candidateId);
        if (mounted.current) setInvalidated(response.calibration_id === candidateId && response.status === "invalid");
      }
    } catch (e) {
      if (mounted.current) {
        if (e instanceof ApiClientError && e.status && e.status < 500) setNotice(e.message);
        else setLost(kind);
      }
    } finally {
      await Promise.all([client.invalidateQueries({queryKey:key}), client.invalidateQueries({queryKey:keys.node(id)}),
        client.invalidateQueries({queryKey:keys.commands(id)}),client.invalidateQueries({queryKey:keys.calibrationHistory(id)})]);
      busy.current = false;
      if (mounted.current) setRequest(undefined);
    }
  }
  return {
    node, target, session: matches ? session : undefined, active: active && { ...active,detail:previous.isSuccess ? previous.data : undefined },
    candidate, observation, result, notice, request, lost, interrupted, ended, invalidated, legacy,
    online, reason, send, check, dismiss, candidateId, loading: answer.isLoading || (candidateId && next.isLoading),
  };
}
export type Row = ReturnType<typeof useProbe>;
export function blocker(row: Row) {
  return row.reason || (!row.online ? "Check the hub connection before continuing." : row.request ? "Waiting for your hub." : null);
}
export function calibrating(row: Row) {
  return row.online && !row.lost && !row.interrupted;
}

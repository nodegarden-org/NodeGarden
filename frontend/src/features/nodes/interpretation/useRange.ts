import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "react-router-dom";
import { ApiClientError } from "../../../api/client";
import { applyRange, captureRangePoint, getRangeEvidence } from "../../../api/analogScaling";
import type { ConfigRevision, NodeActionAvailabilityMap } from "../../../api/nodeDetail";
import { useConfiguration } from "../useConfiguration";
import { configPhase, equivalent, type ConfigReceipt } from "../configurationModel";
import { firmwareKeys } from "../../../hooks/useFirmware";
import { fleetKeys } from "../../../hooks/fleetKeys";
import { nodeDetailKeys as keys } from "../../../hooks/nodeDetailKeys";
import { useNodeLivingCurrent } from "../../../hooks/useLivingCurrent";
import { anchorsMatch, emptyRange, freshReading, output, rangeParams, type RangeDraft } from "./rangeModel";
import type { Context } from "./useProbe";
import type { Target } from "./livingModel";

export type RangeContext = Context & { revision: ConfigRevision; actions: NodeActionAvailabilityMap | null };
const drafts = new Map<string,RangeDraft>();
type Receipt = Omit<ConfigReceipt, "section">;

// Keep just the reviewed public range for a reload. The current command,
// applied revision and payload still have to agree at the Hub.
function receiptKey(target: Target, command: string) {
  return ["range",target.node,target.generation,target.device,target.type,command].join("/");
}
function recalled(target: Target, command: string) {
  try { return JSON.parse(sessionStorage.getItem(receiptKey(target,command)) ?? "null"); }
  catch { return null; }
}

export function rangeKey(target: Target) {
  return [target.node,target.device,target.generation,target.type,target.revision].join("/");
}
export function rememberedRange(target: Target) {
  return drafts.get(rangeKey(target));
}

export function useRange({ node,target,live,reason,revision,actions }: RangeContext) {
  const { node:id, device } = target;
  const [params,setParams] = useSearchParams();
  const client = useQueryClient();
  const config = useConfiguration(node, revision, actions, live);
  const previous = revision.body.devices[device].params;
  const originalUnit = target.type === "analog_soil" ? "%" : typeof previous?.unit === "string" ? previous.unit : "";
  const [d,setDraft] = useState(() => rememberedRange(target) ?? emptyRange(target,originalUnit));
  const [pending,wait] = useState(false);
  const [notice,report] = useState<string>();
  const [uncertain,hold] = useState(false);
  const [now,refresh] = useState(Date.now);
  const [receipt,store] = useState<Receipt>();
  const busy = useRef(false);
  const mounted = useRef(true);
  const ticket = params.get("command");
  const key = [...keys.analogScaling(id),rangeKey(target),"evidence"];
  const proof = useQuery({
    queryKey: key, enabled: d.phase !== "prepare" && !ticket,
    queryFn: async ({ signal }) => {
      const start = Date.now();
      const result = await getRangeEvidence(id,device,signal);
      return { start,result };
    },
    refetchInterval: d.phase === "waiting" ? 3000 : false,
    retry:false,staleTime:0,
  });
  const read = proof.data?.result;
  const sample = read?.latest ?? null;
  const ready = useNodeLivingCurrent(id, proof);
  const blocked = !config.allowed || config.phase !== "in_sync" || !!reason || uncertain
    || d.revision !== target.revision || d.generation !== target.generation;
  const matched = ready && proof.isFetchedAfterMount && anchorsMatch(d,read);
  const fresh = matched && sample && proof.data && freshReading(d,sample,Math.max(0,now-proof.data.start));
  const recorded = ticket && config.state?.command?.command_id === ticket
    && config.state.desired_version === Number(params.get("wanted"))
    && config.state.desired_config?.devices[device]?.type === target.type
    && !!config.state.desired_config.devices[device].params
    && (equivalent(config.state.desired_config.devices[device].params,recalled(target,ticket))
        || (config.state.desired_version > target.revision
          && !equivalent(config.state.desired_config.devices[device].params,previous))) ? {
      commandId:ticket,version:Number(params.get("wanted")),registration:target.generation,
      expected:config.state.desired_config,queued:null,
    } : undefined;
  const result = receipt ?? recorded;
  const outcome = result ? configPhase(node,revision,config.state,config.live,result) : "unknown";
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  useEffect(() => {
    if (!sample) return;
    const timer = window.setInterval(() => refresh(Date.now()), 500);
    return () => window.clearInterval(timer);
  }, [sample]);
  function change(patch: Partial<RangeDraft>) {
    const next = {...d,...patch};
    drafts.set(rangeKey(target),next);
    setDraft(next);
  }
  function reset() {
    // No device change. A new first capture replaces the old pair on
    // the Hub. Never delete another browser's in-flight reading.
    drafts.delete(rangeKey(target));
    setDraft(emptyRange(target,originalUnit));
    report(undefined);
  }
  async function submit(kind: "capture" | "apply") {
    if (busy.current || blocked || !matched || !read || !proof.data || !navigator.onLine ||
        client.getQueryData(key) !== proof.data) return;
    busy.current = true;
    wait(true);
    report(undefined);
    try {
      if (kind === "capture") {
        const value = output(d);
        if (!sample || !freshReading(d,sample,Date.now()-proof.data.start) || value === null) return;
        const which = d.points.length ? "wet" : "dry";
        const response = await captureRangePoint(read,which);
        const next = await proof.refetch();
        const anchor = next.data?.result.anchors[which];
        const points = anchor ? [...d.points,{...anchor,output:value}] : [];
        if (!anchor || !next.isSuccess || response.point !== which || response.device_id !== device || response.node_id !== id ||
            response.raw !== sample.raw || response.reading_time !== sample.reading_time ||
            anchor.raw !== response.raw || anchor.reading_time !== response.reading_time ||
            !anchorsMatch({...d,points}, next.data?.result)) {
          report("The captured reading changed. Check the readings before continuing.");
          return;
        }
        if (mounted.current) change({points,input:"",phase:points.length===2?"review":"waiting"});
      } else {
        const expected = rangeParams(d);
        if (!expected || equivalent(expected,previous)) return;
        const {params,config_push:push} = await applyRange(read,{
          out_dry:d.points[0].output,out_wet:d.points[1].output,unit:d.unit.trim(),
        });
        if (!push?.command?.command_id || push.registration_id !== target.generation || push.desired_version <= target.revision ||
            !equivalent(params,expected) || !equivalent(push.desired_config?.devices[device]?.params,expected)) {
          throw Error("Configuration not confirmed");
        }
        drafts.delete(rangeKey(target));
        if (mounted.current) {
          try { sessionStorage.setItem(receiptKey(target,push.command.command_id),JSON.stringify(expected)); }
          catch { /* Unavailable storage leaves the reload result unconfirmed. */ }
          store({commandId:push.command.command_id,version:push.desired_version,
            expected:push.desired_config,registration:target.generation,queued:null});
          setParams({registration:target.generation,wanted:String(push.desired_version),
            command:push.command.command_id},{replace:true});
        }
      }
    } catch(e) {
      if (mounted.current) {
        if (e instanceof ApiClientError && e.status && e.status < 500) report(e.message);
        else {
          hold(true);
          report("The hub did not confirm this request. Check Configuration before continuing. Nothing is sent again.");
        }
      }
    } finally {
      if (kind === "apply") {
        await Promise.all([keys.node(id),keys.config(id),keys.configRevisions(id),keys.commands(id),fleetKeys.all,firmwareKeys.all]
          .map(queryKey=>client.invalidateQueries({queryKey})));
      }
      busy.current = false;
      if (mounted.current) wait(false);
    }
  }
  const stale = !!sample && !!proof.data && sample.age_seconds * 1000 + Math.max(0,now-proof.data.start) > 60_000;
  return { d, change, reset, submit, pending, blocked, stale, ready:!!fresh && !pending,
    matched,sample,notice,previous, outcome, receipt:result, submitted:!!(ticket || receipt) };
}

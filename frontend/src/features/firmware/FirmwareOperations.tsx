import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { useQueries, useQuery } from "@tanstack/react-query";
import { ArrowRight, Cpu, RotateCw, TriangleAlert } from "lucide-react";
import { ApiClientError } from "../../api/client";
import { getOtaOperation, getOtaRequest, type OtaRequestBinding, type OtaNodeStatus, type OtaOperationSummary, type OtaStatus, type OtaUpdateResponse } from "../../api/firmware";
import { Button, ButtonLink } from "../../design-system/primitives/Button";
import { StateNotice } from "../../design-system/primitives/StateNotice";
import { HardwareStatusAnchor, type HardwareStatus } from "../../design-system/product/HardwareStatus";
import { firmwareKeys, useOtaOperation, useOtaUpdateFlow, useReanchorOtaNode } from "../../hooks/useFirmware";
import { useNodeAssessment } from "../../hooks/useNodeDetail";
import { BoardIllustration } from "../illustrations/Illustration";
import { BlockLink, Title } from "./FirmwarePrimitives";
import { OtaRequestOutcome } from "./OtaUpdateRequest";
import { OperationStage, StageSymbol, type OperationEntry, type OperationSymbol } from "./OperationStage";
import { clockAt, fwMemory, session, type OtaRead } from "./firmwareMemory";
import {
  batchCounts, batchHeadline, batchKind, batchSummary, confirmLabel, firmwareNodes, opStatus, plural,
  revalidate, summaryFromDetail, type Look,
} from "./firmwareModel";
import { firmwareCard, releaseOrder, selectedOf, type Library } from "./library";
import { livingOta, nextStep, recoveryFor, technicalPhase, UNKNOWN_BLOCKS } from "./otaLiving";
import { firmwareLabel, presentReanchorRefusal, presentResult } from "./otaPresentation";
import { countResults, MAX_UPDATE_NODES } from "./otaRequestFlow";
import { acceptedIds, reconcileRequest, validRequest, type Answer, type Receipt } from "./otaReceipt";

const BASE = "/firmware";
const EMPTY_LIBRARY: Library = { listable: false, entries: [] };
type Page = { read: OtaRead; look: Look };

function Loading() {
  return <p role="status" className="ngds-helper">Checking with your hub…</p>;
}

/** Only a confirmed history entry is recoverable. Restoring it never
 * enters the submit / retry flow, even if the HTTP response was lost. */
export function Review(props: Page) {
  const { state } = useLocation();
  const [receipt] = useState<Receipt | undefined>(() => state?.ota);
  if (receipt) {
    if (!validRequest(receipt.request)) return <MissingOperation />;
    if (!("response" in receipt)) {
      return <BoundUpdate {...props} requestKey={receipt.request.request_key} receipt={receipt} />;
    }
    if (receipt.phase !== "done" || receipt.artifact?.sha256 !== receipt.request.artifact_sha256
      || acceptedIds(receipt.request, receipt.response)?.length !== 0) return <MissingOperation />;
    if (props.read.loading) return <Loading />;
    return <ReviewForm {...props} answer={receipt} />;
  }
  return <ReviewForm {...props} />;
}

function ReviewForm({ read, look, answer }: Page & { answer?: Answer }) {
  const { search } = useLocation();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const fwParam = params.get("fw");
  const [asked] = useState(() => {
    const ids = params.get("nodes")?.split(",") ?? [];
    const selected = fwMemory.selected(session);
    return ids.length > 0 && ids.length <= MAX_UPDATE_NODES && fwParam === selected.sha
      && ids.length === selected.ids.length && ids.every((id, i) => id && id === selected.ids[i]) ? ids : [];
  });
  const fromDetail = params.get("source") === "node" && asked.length === 1;
  const assessment = useNodeAssessment(fromDetail ? asked[0] : "", fromDetail);
  const detailBlocked = fromDetail && (!assessment.isSuccess || assessment.isPaused ||
    assessment.data.actions.ota_update?.availability !== "immediate");
  const { flow: current, open, confirm, retry, reset } = useOtaUpdateFlow(request => {
    // Replace this entry before POST, so an interrupted navigation cannot
    // come back as an empty, apparently unsent review.
    navigate({ search }, { replace: true, state: { ota: { request } } });
  });
  const flow = answer ?? current;
  const library = read.library ?? EMPTY_LIBRARY;
  const reviewEntry = (fwParam ? library.entries.find((e) => e.sha256 === fwParam) : library.entries.find((e) => e.current)) ?? null;
  const nodes = useMemo(() => (read.status ? firmwareNodes(read.status, look, reviewEntry) : []), [read.status, look, reviewEntry]);
  /** Set once per review, on the hub's answer: a node that becomes ready later is never added on its own. */
  const [opened, setOpened] = useState<{ dropped: Array<{ id: string; name: string; why: string }>; current: string | null } | null>(null);
  /** The nodes this review is about: the person's selection, then what the last review kept. */
  const [basis, setBasis] = useState<string[]>(asked);

  // Query observers can still expose the last successful snapshot in the
  // same render as refetch(). Require a new answer before reopening.
  const [previousAnswer, setPreviousAnswer] = useState<number | null>(null);
  const waiting = read.loading || read.fetching || (read.live && previousAnswer !== null && previousAnswer === read.at);

  // Bind the reviewed SHA and ordered subset once. No later read may add a target.
  if (!opened && flow.phase === "idle" && read.actionable && read.status && !waiting) {
    const target = reviewEntry && firmwareCard(read.status, library, reviewEntry).target;
    const r = revalidate(basis, nodes);
    const current = read.status.current_firmware?.sha256 ?? null;
    setOpened({ dropped: r.dropped, current });
    if (target && r.kept.length) open(r.kept, target);
  }

  useEffect(() => {
    if (flow.phase !== "done" || answer) return;
    const ops = acceptedIds(flow.request, flow.response);
    if (!ops) return;
    const kept = fwMemory.selected(session);
    fwMemory.setSelected(session, kept.sha, kept.ids.filter((id) => !flow.request.node_ids.includes(id)));
    const to = ops.length
      ? BASE + "/update?ops=" + ops.map(encodeURIComponent).join(",") + "&request=" + flow.request.request_key
      : { search };
    navigate(to, { replace: true, state: { ota: flow } });
  }, [flow, answer, navigate, search]);

  if (flow.phase === "done" && !acceptedIds(flow.request, flow.response)) return <MissingOperation />;

  const byId = new Map(nodes.map((n) => [n.id, n]));
  const selectedNow = selectedOf(library, fwMemory.firmware(session)).entry;
  const currentNow = library.entries.find((e) => e.current) ?? null;
  if (flow.phase === "idle" && !opened && waiting) return <Loading />;
  // A fresh tab may have the URL but no original confirmation. An active
  // operation is not evidence that this review sent it (or sent nothing).
  if (flow.phase === "idle" && !asked.length && params.has("nodes")) {
    const targets = new Set(params.get("nodes")?.split(","));
    if (!read.live || read.status?.nodes.some(n => targets.has(n.node_id) && n.pending_ota)) {
      return <MissingOperation />;
    }
  }
  if (flow.phase === "idle" && !opened) {
    return (
      <div className="hw-workspace hw-narrow hw-fwreview" data-firmware="review" data-review="no-answer">
        <Title>Your hub isn't answering.</Title>
        <StateNotice kind="unavailable" title="Nothing can be reviewed">An update can be reviewed once your hub answers again. Nothing was sent.</StateNotice>
        <div className="hw-actions"><ButtonLink variant="secondary" href={BASE}>Back to firmware</ButtonLink></div>
      </div>
    );
  }

  const bound = flow.phase === "idle" ? null : flow.artifact;
  const ids = flow.phase === "confirming" ? flow.nodeIds : flow.phase === "idle" ? [] : flow.request.node_ids;
  const boundEntry = flow.phase === "idle" ? null : library.entries.find((e) => e.sha256 === flow.artifact.sha256) ?? null;
  const why: "hub" | "gone" | "reselected" | null = flow.phase !== "confirming"
    ? null
    : (opened?.current === flow.artifact.sha256 || !fwMemory.firmware(session)) && currentNow?.sha256 !== flow.artifact.sha256
      ? "hub"
      : !boundEntry
        ? "gone"
        : selectedNow?.sha256 !== flow.artifact.sha256
          ? "reselected"
          : null;
  const changed = why !== null;
  const stale = flow.phase === "confirming" ? revalidate(flow.nodeIds, nodes).dropped : [];
  const blocked = changed || stale.length > 0 || !read.actionable || detailBlocked;
  const reviewAgain = () => {
    if (flow.phase === "confirming") setBasis(flow.nodeIds);
    else if (flow.phase === "failed") {
      setBasis(flow.request.node_ids);
      navigate({ search }, { replace: true, state: null });
    }
    setPreviousAnswer(read.at);
    setOpened(null);
    reset();
    read.refresh();
  };

  if (flow.phase === "idle") {
    const nothing = !read.status || !reviewEntry || !firmwareCard(read.status, library, reviewEntry).target;
    return (
      <div className="hw-workspace hw-narrow hw-fwreview" data-firmware="review" data-review="empty">
        <Title>{nothing ? "There's nothing to update to." : "No node to update."}</Title>
        <StateNotice kind="info" title={nothing ? "Your hub has no firmware it can send over the air" : "None of these nodes is ready now"} live={false}>
          {opened?.dropped.length ? opened.dropped.map((d) => <span key={d.id} className="hw-fwdropped"><strong>{d.name}</strong>: {d.why} </span>) : "Nothing was sent."}
        </StateNotice>
        <div className="hw-actions"><ButtonLink variant="secondary" href={BASE}>Back to firmware</ButtonLink></div>
      </div>
    );
  }

  const art = ids.slice(0, 3).map((id) => byId.get(id)?.art ?? look(id).art);
  const submitting = flow.phase === "submitting";
  const done = flow.phase === "done" ? flow.response : null;
  const doneWithout = done && !done.results.some((r) => r.status === "created" || r.status === "replayed");
  const n = ids.length;
  // A downgrade is told apart (wording only: the hub has no downgrade rule and checks this file and each node as for any update).
  const olderFor = ids.filter((id) => releaseOrder(bound!.version, byId.get(id)?.entry.fw_version) === -1);
  const downgrade = olderFor.length > 0;
  const confirmText = downgrade ? (n === 1 ? "Install older firmware" : `Install on ${n} nodes`) : confirmLabel(n);
  const leadName = byId.get(ids[0])?.name ?? ids[0];
  const lead = downgrade && n === 1
    ? `${leadName} will go back to firmware ${bound!.version}.`
    : n === 1 ? `${leadName} will update to firmware ${bound!.version}.` : `${n} nodes will ${downgrade ? "install" : "update to"} firmware ${bound!.version}.`;

  return (
    <div className="hw-workspace hw-narrow hw-fwreview" data-firmware="review" data-review={flow.phase} data-request-key={flow.phase !== "confirming" ? flow.request.request_key : undefined}>
      <div className="hw-fwstack" data-count={Math.min(n, 3)} aria-hidden="true">
        {art.map((a, i) => <span key={i} className="hw-fwstack__art"><BoardIllustration node={a} /></span>)}
      </div>
      <Title lead={lead}>Ready when you are.</Title>

      {opened && opened.dropped.length > 0 && flow.phase === "confirming" && (
        <StateNotice kind="info" title={`Left out: ${opened.dropped.map((d) => d.name).join(", ")}`} live={false}>
          {opened.dropped.map((d) => <span key={d.id} className="hw-fwdropped"><strong>{d.name}</strong>: {d.why} </span>)}
        </StateNotice>
      )}

      <section className="hw-fwreview__firmware" aria-labelledby="rv-fw" data-sha={bound!.sha256} data-role={boundEntry ? (boundEntry.current ? "current" : "stored") : undefined}>
        <h2 id="rv-fw" className="hw-fwreview__label">Firmware</h2>
        <p className="hw-fwreview__version">{bound!.version}</p>
        <p className="hw-fwreview__build">Build <span className="hw-mono">{bound!.build_hash}</span></p>
        {boundEntry && !boundEntry.current && <p className="hw-fwreview__context" data-context>Uploaded earlier · your hub's current firmware is {currentNow ? firmwareLabel(currentNow.version, currentNow.build_hash) : "none"}. Your hub checks this file again when you confirm.</p>}
        <p className="hw-fwreview__shalabel">SHA-256</p>
        <p className="hw-mono hw-fwsha hw-fwreview__sha" data-review-sha>{bound!.sha256}</p>
      </section>

      <section className="hw-fwreview__nodes" aria-labelledby="rv-nodes">
        <h2 id="rv-nodes" className="hw-fwreview__label">{plural(n, "node", "nodes")}</h2>
        <ul className="hw-fwrows" role="list">
          {ids.map((id) => {
            const node = byId.get(id);
            const result = done?.results.find((r) => r.node_id === id);
            return (
              <li key={id} className="hw-fwrow" data-node={id}>
                <span className="hw-fwrow__art"><HardwareStatusAnchor art={<BoardIllustration node={node?.art ?? look(id).art} />} status={node?.status ?? null} /></span>
                <span className="hw-fwrow__who">
                  <span className="hw-fwrow__name">{node?.name ?? id}</span>
                  <span className="hw-fwrow__ver">{node?.from ?? "Unknown firmware"}<ArrowRight aria-hidden="true" /><span className="ngds-sr-only"> to </span>{firmwareLabel(bound!.version, bound!.build_hash)}{olderFor.includes(id) && <span className="hw-fwrow__older" data-older> · older</span>}</span>
                  {result && <span className="hw-fwrow__result" data-result={result.status}>{presentResult(result).label}: {presentResult(result).message}</span>}
                </span>
              </li>
            );
          })}
        </ul>
      </section>

      <p className="hw-fwreview__restart"><RotateCw aria-hidden="true" /> Each node restarts to install; readings may pause.</p>

      {downgrade && flow.phase === "confirming" && (
        <div className="hw-fwwarn" data-downgrade>
          <TriangleAlert aria-hidden="true" />
          <div>
            <p className="hw-fwwarn__title">This installs an older release</p>
            <p>{olderFor.length === n ? (n === 1 ? "This node runs" : "These nodes run") : `${olderFor.length} of these nodes ${olderFor.length === 1 ? "runs" : "run"}`} newer firmware than {bound!.version}, so anything added since may no longer be there. Your hub checks this file and each node again, as for any update.</p>
          </div>
        </div>
      )}

      {changed && (
        why === "hub"
          ? (
              <StateNotice kind="info" title="The firmware on your hub changed" action={<ButtonLink variant="primary" href={BASE}>Back to firmware</ButtonLink>}>
                Your hub now has {currentNow ? `firmware ${firmwareLabel(currentNow.version, currentNow.build_hash)}` : "no firmware it can send"}. This review was for {firmwareLabel(bound!.version, bound!.build_hash)}, so it can't be confirmed any more. Nothing was sent.
              </StateNotice>
            )
          : (
              <StateNotice kind="info" title={why === "gone" ? "This firmware isn't listed any more" : "You selected different firmware"} action={<ButtonLink variant="primary" href={BASE}>Back to firmware</ButtonLink>}>
                This review was for {firmwareLabel(bound!.version, bound!.build_hash)}{selectedNow ? `; the selected firmware is now ${firmwareLabel(selectedNow.version, selectedNow.build_hash)}` : ""}, so it can't be confirmed. Nothing was sent.
              </StateNotice>
            )
      )}
      {!changed && stale.length > 0 && (
        <StateNotice kind="info" title={stale.length === 1 ? `${stale[0].name} isn't ready any more` : `${stale.length} nodes aren't ready any more`} action={<Button variant="primary" onClick={reviewAgain}>Review again</Button>}>
          {stale.map((d) => <span key={d.id} className="hw-fwdropped"><strong>{d.name}</strong>: {d.why} </span>)} Nothing was sent.
        </StateNotice>
      )}
      {detailBlocked && flow.phase === "confirming" && !stale.length && (
        <StateNotice kind="info" title="Update on hold">Node Info has to confirm that this node is ready.</StateNotice>
      )}
      {!read.live && flow.phase === "confirming" && (
        <StateNotice kind="unavailable" title="Your hub isn't answering">You can confirm once it answers again. Nothing was sent.</StateNotice>
      )}
      {flow.phase === "failed" && (
        <StateNotice
          kind="error"
          title={flow.error.retryable ? "Your hub didn't confirm the request" : "Your hub refused the request"}
          action={flow.error.retryable
            ? <Button variant="primary" disabled={!read.actionable} onClick={retry}>Try again</Button>
            : <Button variant="primary" onClick={reviewAgain}>Start a new review</Button>}
        >
          {flow.error.message}
        </StateNotice>
      )}
      {doneWithout && (
        <StateNotice kind="info" title="No node was updated" live={false}>
          Your hub accepted none of these nodes; each one says why above.
        </StateNotice>
      )}
      {submitting && <p className="ngds-helper" role="status" data-sending>Sending your request to the hub…</p>}

      <div className="hw-done__actions hw-fwreview__actions">
        {flow.phase === "confirming" && (
          <Button
            variant="primary"
            block
            disabled={blocked}
            onClick={confirm}
          >
            {confirmText}
          </Button>
        )}
        {submitting && <Button variant="primary" block disabled>{confirmText}</Button>}
        {doneWithout
          ? <BlockLink variant="secondary" href={BASE}>Back to firmware</BlockLink>
          : <BlockLink variant="secondary" href={BASE}>Not now</BlockLink>}
      </div>
    </div>
  );
}

/* =====================================================================
 * Living Update
 * ===================================================================== */

type Located = { nodeId: string | null; node: OtaNodeStatus | null; op: OtaOperationSummary | null; opId: string };

/** One operation, from the node's read-model entry, else from its own detail. */
function locate(status: OtaStatus | null, opId: string): Located {
  for (const n of status?.nodes ?? []) {
    if (n.pending_ota?.operation_id === opId) return { nodeId: n.node_id, node: n, op: n.pending_ota, opId };
    if (n.latest_terminal_ota?.operation_id === opId) return { nodeId: n.node_id, node: n, op: n.latest_terminal_ota, opId };
  }
  return { nodeId: null, node: null, op: null, opId };
}

export function LivingUpdate(props: Page) {
  const { state } = useLocation();
  const [params] = useSearchParams();
  const ids = (params.get("ops") ?? "").split(",").filter(Boolean);
  const key = params.get("request");
  if (key !== null) return <BoundUpdate {...props} requestKey={key} receipt={state?.ota} urlIds={ids} />;
  // Historical operation-only links remain usable without a request.
  return <OperationList {...props} ids={[...new Set(ids)]} />;
}

type Sent = { response: OtaUpdateResponse; requestKey: string };

function BoundUpdate({ requestKey, receipt, urlIds, ...props }: Page & {
  requestKey: string; receipt?: Receipt; urlIds?: string[];
}) {
  const query = useQuery({
    queryKey: [...firmwareKeys.ota(), "request", requestKey],
    queryFn: ({ signal }) => getOtaRequest(requestKey, signal),
    enabled: props.read.live && /^ui-[a-f0-9]{32}$/.test(requestKey),
    retry: false,
  });
  if (props.read.loading || query.isLoading) return <Loading />;
  const binding = query.data;
  if (!binding || query.isError) return <MissingOperation />;
  const ids = reconcileRequest(requestKey, binding, receipt);
  if (!ids || (urlIds && (ids.length !== urlIds.length || !ids.every(id => urlIds.includes(id))))) {
    return <MissingOperation />;
  }
  const sent = receipt && "response" in receipt ? { response: receipt.response, requestKey } : undefined;
  return <OperationList {...props} ids={ids} sent={sent} binding={binding} />;
}

// Fetch only operations no longer represented in the Hub's two per-node slots.
// Never substitute an unrelated, newer operation when an ID has aged out.
function OperationList({ read, look, ids, sent, binding }: Page & {
  ids: string[]; sent?: Sent; binding?: OtaRequestBinding;
}) {
  const valid = ids.length > 0 && ids.length <= MAX_UPDATE_NODES;
  const entries = valid ? ids.map(id => locate(read.status, id)) : [];
  const missing = entries.filter(e => !e.op);
  const details = useQueries({ queries: missing.map(({ opId }) => ({
    queryKey: firmwareKeys.operation(opId),
    queryFn: ({ signal }: { signal: AbortSignal }) => getOtaOperation(opId, signal),
    enabled: read.live,
    staleTime: 0,
    retry: false,
  })) });
  if (read.loading || details.some(d => d.isLoading)) return <Loading />;
  for (const [i, entry] of missing.entries()) {
    const detail = details[i].data;
    if (detail && detail.operation_id === entry.opId && !details[i].isError) {
      entry.nodeId = detail.node_id;
      entry.node = read.status?.nodes.find(n => n.node_id === detail.node_id) ?? null;
      entry.op = summaryFromDetail(detail);
    }
  }
  if (!valid) return <MissingOperation />;
  if (binding && entries.some(e => e.op && (e.op.artifact_sha256 !== binding.artifact_sha256
    || !binding.operations.some(o => o.operation_id === e.opId && o.node_id === e.nodeId)))) return <MissingOperation />;
  if (entries.length === 1 && (!binding || binding.node_ids.length === 1)) {
    return <NodeFocus read={read} look={look} nodeId={entries[0].nodeId ?? ""} opId={ids[0]} sent={sent?.response} />;
  }
  return <FleetUpdate read={read} look={look} entries={entries} sent={sent} />;
}

function MissingOperation() {
  return (
    <div className="hw-workspace hw-narrow">
      <Title>Update unavailable</Title>
      <p role="status">Your hub could not confirm this operation.</p>
      <ButtonLink variant="secondary" href={BASE}>Back to firmware</ButtonLink>
    </div>
  );
}

const FLEET_SYMBOL: Record<ReturnType<typeof batchHeadline>["tone"], OperationSymbol> = {
  working: "working",
  confirmed: "confirmed",
  checking: "checking",
  attention: "attention",
  neutral: "history",
};

function FleetUpdate({ read, look, entries, sent }: { read: OtaRead; look: Look; entries: Located[]; sent?: Sent }) {
  const titleRef = useRef<HTMLHeadingElement>(null);
  const counts = batchCounts(entries.map((e) => e.op));
  const rejected = sent?.response.results.filter((r) => r.status === "rejected" || r.status === "already_current") ?? [];
  const verdict = rejected.length && counts.updating === 0 && counts.confirmed === entries.length
    ? { headline: "Some nodes weren’t updated.", tone: "attention" as const }
    : batchHeadline(counts);
  const live = read.live;
  const tone = live ? verdict.tone : "neutral";
  const headline = live ? verdict.headline : "Your hub isn't answering.";
  useEffect(() => { titleRef.current?.focus({ preventScroll: true }); }, [headline]);
  const first = entries.find(e => e.op)?.op;
  const target = entries.every(e => e.op?.artifact_sha256 === first?.artifact_sha256) ? first : null;
  const affected = entries.filter((e) => ["unknown", "rolled_back", "not_installed", "closed", "missing"].includes(batchKind(e.op)));
  const rest = entries.filter((e) => !affected.includes(e));
  const arts = entries.slice(0, 3).map((e) => (e.nodeId ? look(e.nodeId).art : undefined));
  const replayed = sent ? countResults(sent.response).replayed : 0;

  return (
    <div className="hw-workspace hw-fwfleet" data-firmware="fleet" data-tone={tone} data-live={live || undefined}>
      <div className="hw-fwfleet__hero">
        <span className="hw-fwfleet__aura" aria-hidden="true" />
        <span className="hw-fwstack" data-count={arts.length} aria-hidden="true">
          {arts.map((a, i) => <span key={i} className="hw-fwstack__art"><BoardIllustration node={a} /></span>)}
        </span>
        <StageSymbol symbol={FLEET_SYMBOL[tone]} />
      </div>
      <div className="hw-title hw-fwfleet__title">
        <h1 id="page-title" ref={titleRef} tabIndex={-1} className="hw-title__h" aria-live="polite">{headline}</h1>
        <p className="hw-title__lead">
          {live
            ? `${plural(entries.length + rejected.length, "node", "nodes")}${target ? ` · to firmware ${firmwareLabel(target.target_version, target.target_build_hash)}` : ""}`
            : `This is the last we heard, at ${clockAt(read.at)}. It isn't current until your hub answers again.`}
        </p>
      </div>
      <ul className="hw-fwcounts" aria-label="Where the update stands" data-counts>
        {batchSummary(counts).map((s) => <li key={s} data-historical={!live || undefined}>{s}</li>)}
      </ul>
      {live && counts.updating > 0 && <p className="ngds-helper hw-fwfleet__leave">You can <a className="hw-link" href={BASE}>leave this page</a>; your hub keeps going. Each node restarts to install; readings may pause.</p>}

      {affected.length > 0 && (
        <section className="hw-section hw-fwfleet__group" aria-labelledby="fl-affected" data-group="affected">
          <h2 id="fl-affected" className="hw-section__title">{live ? "Needs a look" : "Needed a look"} <span className="ngds-helper">{affected.length}</span></h2>
          <MiniGrid entries={affected} live={live} look={look} />
        </section>
      )}
      <section className="hw-section hw-fwfleet__group" aria-labelledby="fl-rest" data-group="rest">
        <h2 id="fl-rest" className="hw-section__title">{counts.updating > 0 ? "Your nodes" : "Updated"} <span className="ngds-helper">{rest.length}</span></h2>
        {rest.length ? <MiniGrid entries={rest} live={live} look={look} /> : <p className="ngds-helper">None yet.</p>}
      </section>

      {rejected.length > 0 && (
        <StateNotice kind="info" title={`${plural(rejected.length, "node wasn't", "nodes weren't")} updated`} live={false}>
          {rejected.map((r) => {
            const name = read.status?.nodes.find((n) => n.node_id === r.node_id)?.name ?? r.node_id;
            return <span key={r.node_id} className="hw-fwdropped"><strong>{name}</strong>: {presentResult(r).message} </span>;
          })}
        </StateNotice>
      )}
      {replayed > 0 && <p className="ngds-helper" data-replayed>Your hub had already started {replayed === 1 ? "one of these updates" : `${replayed} of these updates`} from this same request, so nothing was sent twice.</p>}

      <div className="hw-done__actions hw-fwfleet__actions">
        <BlockLink variant={counts.updating > 0 ? "secondary" : "primary"} href={BASE}>Back to firmware</BlockLink>
      </div>
      <details className="hw-more hw-more--center hw-done__tech">
        <summary>Technical details</summary>
        <div className="hw-done__techbody">
          {sent && <OtaRequestOutcome response={sent.response} nodes={read.status?.nodes ?? []} />}
          <dl className="hw-dl">
            {sent && <><dt>Request key</dt><dd className="hw-mono" data-request-key>{sent.requestKey}</dd></>}
            {sent && <><dt>Requested SHA-256</dt><dd className="hw-mono hw-fwsha" data-sent-sha>{sent.response.artifact_sha256}</dd></>}
            {target && <><dt>Target SHA-256</dt><dd className="hw-mono hw-fwsha" data-result-sha>{target.artifact_sha256}</dd></>}
            <dt>Operations</dt><dd>{entries.map((e) => <span key={e.opId} className="hw-fwtech__op">{e.opId}: {e.op ? technicalPhase(e.op) : "not found on the hub"}</span>)}</dd>
          </dl>
        </div>
      </details>
    </div>
  );
}

/** Compact cards: art, an individual indicator, the name; each opens its node's own Living Update. */
function MiniGrid({ entries, live, look }: { entries: Located[]; live: boolean; look: Look }) {
  return (
    <ul className="hw-fwmini-grid" role="list">
      {entries.map((e) => {
        const status: HardwareStatus = !e.op ? { tone: "neutral", symbol: "unknown", text: "Not found on your hub" } : live ? opStatus(e.op) : { tone: "neutral", symbol: "history", text: `Last known: ${opStatus(e.op).text.toLowerCase()}` };
        const name = e.node?.name ?? e.nodeId ?? "Unknown node";
        const art = e.nodeId ? look(e.nodeId).art : undefined;
        const body = (
          <>
            <span className="hw-fwmini__art"><HardwareStatusAnchor art={<BoardIllustration node={art} />} status={status} historical={!live} /></span>
            <span className="hw-fwmini__name">{name}</span>
            <span className="hw-fwmini__state" data-tone={status.tone}>{status.text}</span>
          </>
        );
        return (
          <li key={e.opId}>
            {e.nodeId
              ? <a className="hw-fwmini" href={`${BASE}/node/${encodeURIComponent(e.nodeId)}?op=${encodeURIComponent(e.opId)}`} data-node={e.nodeId} data-kind={batchKind(e.op)}>{body}</a>
              : <span className="hw-fwmini" data-kind="missing">{body}</span>}
          </li>
        );
      })}
    </ul>
  );
}

/* =====================================================================
 * One node: its Living Update, outcome and recovery
 * ===================================================================== */

export function NodeFocus({ read, look, nodeId, opId, sent }: Page & { nodeId: string; opId: string | null; sent?: OtaUpdateResponse }) {
  const titleRef = useRef<HTMLHeadingElement>(null);
  const node = read.status?.nodes.find((n) => n.node_id === nodeId) ?? null;
  const located = opId ? locate(read.status, opId) : null;
  const detail = useOtaOperation(opId, read.live);
  const record = detail.data?.operation_id === opId && detail.data.node_id === nodeId && !detail.isError ? detail.data : null;
  const op = opId
    ? (located?.nodeId === nodeId ? located.op : record && summaryFromDetail(record))
    : node?.pending_ota ?? node?.latest_terminal_ota ?? null;
  const recovering = fwMemory.recovering(session, nodeId);
  const reanchor = useReanchorOtaNode(nodeId);
  const inFlight = useRef(false);
  const at = look(nodeId);
  const name = node?.name ?? nodeId;
  const [step, setStep] = useState<"idle" | "confirm" | "sending" | "refused">("idle");
  const [refusal, setRefusal] = useState<string | null>(null);

  const living = op ? livingOta(op, { live: read.live, node }) : null;
  // Admission for a new update (OD-P42-2): the hub's read model for this node and the selected firmware.
  const library = read.library ?? EMPTY_LIBRARY;
  const selEntry = selectedOf(library, fwMemory.firmware(session)).entry;
  const selTarget = read.status && selEntry ? firmwareCard(read.status, library, selEntry).target : null;
  const fwNode = read.status ? firmwareNodes(read.status, look, selEntry).find((n) => n.id === nodeId) ?? null : null;
  const reviewHref = selTarget ? `${BASE}/review?nodes=${encodeURIComponent(nodeId)}&fw=${selTarget.sha256}` : null;
  function chooseNode() {
    if (selTarget) fwMemory.setSelected(session, selTarget.sha256, [nodeId]);
  }
  const view = recovering !== undefined ? "recovery-reanchor" : living?.view ?? "idle";
  useEffect(() => { titleRef.current?.focus({ preventScroll: true }); }, [view, step]);

  // Success: the transition plays once, and only when this page load saw the update running.
  const opKey = op?.operation_id ?? null;
  const livingView = living?.view ?? null;
  useEffect(() => { if (opKey && livingView === "updating") fwMemory.markRunning(session, opKey); }, [opKey, livingView]);
  const [entry, setEntry] = useState<{ id: string; motion: OperationEntry } | null>(null);
  // Chosen once, when the success first appears (P3 Living Apply's rule): handed over from a running update, first seen here, or already shown.
  if (livingView === "succeeded" && opKey && entry?.id !== opKey) {
    setEntry({ id: opKey, motion: fwMemory.shown(session, opKey) ? "settled" : fwMemory.seenRunning(session, opKey) ? "transition" : "reveal" });
  }
  const successEntry = entry?.motion;
  useEffect(() => { if (livingView === "succeeded" && opKey) fwMemory.markShown(session, opKey); }, [livingView, opKey]);

  if (read.loading && !op) return <Loading />;
  if (read.live && opId && !op) return detail.isLoading ? <Loading /> : <MissingOperation />;
  if (!node && !op) {
    return (
      <div className="hw-workspace hw-narrow" data-firmware="node-missing">
        <Title>{read.status ? "This node isn't on your hub." : "Your hub isn't answering."}</Title>
        <StateNotice kind={read.status ? "empty" : "unavailable"} title={read.status ? "Nothing to show" : "Nothing can be shown"} live={false}>
          {read.status ? "Your hub doesn't list this node." : "Once your hub answers, this page shows the node's firmware."}
        </StateNotice>
        <div className="hw-actions"><ButtonLink variant="secondary" href={BASE}>Back to firmware</ButtonLink></div>
      </div>
    );
  }

  /* ---------- Recovery started here: until the node reports in ---------- */
  if (recovering !== undefined && node && !node.pending_ota && !node.ota_authority.fenced) {
    const seen = node.ota_session?.last_seen_at;
    const back = read.actionable && !!seen && (recovering === null || Date.parse(seen) > Date.parse(recovering))
      && node.ota_eligible && node.ota_eligibility.eligible && node.ota_eligibility.reason_codes.length === 0;
    return (
      <OperationStage
        view={back ? "recovered-reanchor" : "recovering-reanchor"}
        tone={!read.live ? "neutral" : back ? "confirmed" : "working"}
        symbol={!read.live ? "history" : back ? "confirmed" : "working"}
        entry={back ? "reveal" : null}
        art={at.art}
        titleRef={titleRef}
        headline={!read.live ? "Your hub isn't answering." : back ? "Your node is back." : "Reconnecting your node."}
        lead={!read.live
          ? "This is the last we heard. It isn't current until your hub answers again."
          : back
            ? "It reported in from its new registration. Its name, Garden and history stayed as they were."
            : "Your hub accepted. It's waiting for your node to report in."}
        nodeName={name}
        gardenName={at.garden}
        systemName={at.system}
        status={!read.live ? "Last known: waiting for the node" : back ? "Reported in" : "Waiting for the node"}
        readings={back ? `Running ${firmwareLabel(node.fw_version, node.fw_build_hash)}${node.ota_eligible ? " · updates over the air again" : ""}` : "Its settings are sent to it again through the usual commands."}
        readingsKind={back ? "confirmed" : "guidance"}
        actions={<div className="hw-done__actions"><BlockLink variant={back ? "primary" : "secondary"} href={BASE} onClick={() => { if (back) fwMemory.clearRecovering(session, nodeId); }}>Back to firmware</BlockLink></div>}
        notes={!back && read.live ? <p className="ngds-helper hw-done__leave">You can <a className="hw-link" href={BASE}>leave this page</a>; your hub keeps going.</p> : null}
        technical={<NodeTechnical node={node} op={null} />}
      />
    );
  }

  const recovery = recoveryFor(node, op, read.live);

  /* ---------- Re-anchor: a guided reconnection, intent only ---------- */
  if (recovery.kind === "reanchor" && (step === "confirm" || step === "sending")) {
    const send = () => {
      if (!node || !read.actionable || inFlight.current) return;
      inFlight.current = true;
      setStep("sending");
      reanchor.mutate(undefined, {
        onSuccess: (result) => {
          if (result.node_id === nodeId && result.reanchored) {
            fwMemory.setRecovering(session, nodeId, node.ota_session?.last_seen_at ?? null);
          }
          setStep("idle");
        },
        onError: (error) => {
          setRefusal(error instanceof ApiClientError && error.code
            ? presentReanchorRefusal(error.code, error.message).message
            : "No confirmation reached this browser. Check the node’s status before trying again.");
          setStep("refused");
        },
        onSettled: () => { inFlight.current = false; },
      });
    };
    return (
      <div className="hw-workspace hw-narrow hw-fwreview hw-fwrecover" data-firmware="reanchor-confirm">
        <div className="hw-fwstack" data-count={1} aria-hidden="true"><span className="hw-fwstack__art"><BoardIllustration node={at.art} /></span></div>
        <Title lead="Your hub takes it back under its care and sends it its saved settings again.">Reconnect {name} to your hub?</Title>
        <ul className="hw-list hw-fwrecover__facts">
          <li>It stays the same node: its name, Garden and history are kept.</li>
          <li>It starts a new registration with your hub, so earlier update commands no longer apply.</li>
          <li>Any unresolved update closes without an installation result. No firmware is installed.</li>
          <li>This tells your hub what you'd like. Your hub checks for itself whether it can, and nothing changes unless it agrees.</li>
        </ul>
        {step === "sending" && <p className="ngds-helper" role="status">Asking your hub…</p>}
        <div className="hw-done__actions">
          <Button variant="primary" block disabled={step === "sending" || !read.actionable} onClick={send}>Reconnect</Button>
          <Button variant="secondary" block disabled={step === "sending"} onClick={() => setStep("idle")}>Not now</Button>
        </div>
      </div>
    );
  }

  const recoveryActions = (primary: boolean): ReactNode => {
    if (step === "refused" && refusal) {
      return (
        <>
          <StateNotice kind="info" title="Reconnection not confirmed" live={false}>{refusal}</StateNotice>
          <Button variant="secondary" block onClick={() => { setStep("idle"); setRefusal(null); }}>OK</Button>
        </>
      );
    }
    if (recovery.kind === "reanchor") return <Button variant={primary ? "primary" : "secondary"} block onClick={() => setStep("confirm")}>Reconnect to your hub</Button>;
    if (recovery.kind === "usb_reinstall") return <BlockLink variant={primary ? "primary" : "secondary"} href={`${BASE}?reinstall_node=${encodeURIComponent(nodeId)}`}>Reinstall over USB</BlockLink>;
    if (recovery.kind === "reanchor_refused") return <StateNotice kind="info" title="Recovery isn't available right now" live={false}>{recovery.reason.message}</StateNotice>;
    return null;
  };

  /* ---------- No update on record: why, and recovery where the hub allows it ---------- */
  if (!op || !living) {
    const reason = node!.ota_eligibility.reason_codes[0] ?? node!.ota_blocked_reason;
    const fw = fwNode ?? firmwareNodes(read.status!, look).find((n) => n.id === nodeId)!;
    const needs = recovery.kind !== "none";
    const unconfirmed = at.configurationUnknown && fw.reasons[0]?.code === "config_pending";
    return (
      <OperationStage
        view={needs ? `recovery-${recovery.kind}` : "idle"}
        tone={!read.live ? "neutral" : needs ? "attention" : "neutral"}
        symbol={!read.live ? "history" : needs ? "attention" : "checking"}
        entry={null}
        art={at.art}
        titleRef={titleRef}
        headline={!read.live ? "Your hub isn't answering." : needs ? "Let's get this sorted."
          : unconfirmed ? "Update on hold." : fw.group === "ready" ? "Ready to update." : "Nothing to do right now."}
        lead={!read.live ? "This is the last we heard. It isn't current until your hub answers again." : fw.line}
        nodeName={name}
        gardenName={at.garden}
        systemName={at.system}
        status={!read.live ? `Last known: ${fw.status.text.toLowerCase()}` : fw.status.text}
        readings={`Runs ${fw.from}`}
        readingsKind="guidance"
        actions={(
          <div className="hw-done__actions">
            {read.live && recoveryActions(true)}
            {read.live && fw.group === "ready" && reviewHref && <BlockLink variant="primary" href={reviewHref} onClick={chooseNode}>Review the update</BlockLink>}
            <BlockLink variant="secondary" href={BASE}>Back to firmware</BlockLink>
          </div>
        )}
        notes={reason && needs ? <p className="ngds-helper">{recovery.kind === "usb_reinstall" ? "A USB reinstall keeps the node, its name, Garden and history." : recovery.kind === "reanchor" ? "Reconnecting needs your node to be online; your hub checks that itself." : null}</p> : null}
        technical={<NodeTechnical node={node} op={null} />}
      />
    );
  }

  /* ---------- The Living Update and its outcome ---------- */
  const terminalOther = living.tone === "attention" || living.view === "abandoned" || recovery.kind !== "none";
  const result = sent?.results.find((r) => r.node_id === nodeId);
  const next = nextStep(living.view, {
    selectable: read.live && !!selTarget && fwNode?.group === "ready",
    reason: read.live && fwNode && fwNode.group !== "ready" ? fwNode.line : null,
    target: selTarget ? firmwareLabel(selTarget.version, selTarget.build_hash) : null,
  });
  const recovers = terminalOther && read.live && (recovery.kind === "reanchor" || recovery.kind === "usb_reinstall");
  const backPrimary = living.view !== "updating" && !(next.kind === "new_update" && next.primary && recovery.kind === "none") && !recovers;
  return (
    <OperationStage
      view={living.view}
      tone={living.tone}
      symbol={living.symbol}
      entry={living.view === "succeeded" ? successEntry ?? "settled" : null}
      art={at.art}
      titleRef={titleRef}
      headline={living.headline}
      lead={living.lead}
      nodeName={name}
      gardenName={at.garden}
      systemName={at.system}
      status={living.status}
      readings={living.line}
      readingsKind={living.view === "succeeded" ? "confirmed" : "guidance"}
      extra={(
        <>
          <p className="hw-fwtarget" data-target-sha={op.artifact_sha256}>
            <Cpu aria-hidden="true" /> Firmware {firmwareLabel(op.target_version, op.target_build_hash)}
          </p>
          {living.view === "unknown" && (
            <div className="hw-fwguide" data-guide="unknown">
              <p className="hw-fwguide__title">Why there's no new update</p>
              <p>{UNKNOWN_BLOCKS}</p>
            </div>
          )}
          {next.kind === "new_update" && recovery.kind === "none" && (
            <div className="hw-fwguide" data-guide="new_update">
              <p className="hw-fwguide__title">What you can do</p>
              <p>Your hub would accept a new update to {next.target} for this node. Nothing is sent until you review and confirm it.</p>
            </div>
          )}
          {next.kind === "not_now" && recovery.kind === "none" && (
            <div className="hw-fwguide" data-guide="not_now">
              <p className="hw-fwguide__title">A new update isn't possible right now</p>
              <p>{next.reason}</p>
            </div>
          )}
        </>
      )}
      actions={(
        <div className="hw-done__actions">
          {terminalOther && read.live && recoveryActions(true)}
          {next.kind === "new_update" && recovery.kind === "none" && reviewHref && <BlockLink variant={next.primary ? "primary" : "secondary"} href={reviewHref} onClick={chooseNode}>Start a new update</BlockLink>}
          <BlockLink variant={backPrimary ? "primary" : "secondary"} href={BASE}>Back to firmware</BlockLink>
        </div>
      )}
      notes={(
        <>
          {living.leaveSafe && read.live && <p className="ngds-helper hw-done__leave">You can <a className="hw-link" href={BASE}>leave this page</a>; your hub keeps going.</p>}
          {result?.status === "replayed" && <p className="ngds-helper" data-replayed>Your hub had already started this update from the same request, so nothing was sent twice.</p>}
        </>
      )}
      technical={<NodeTechnical node={node} op={op} requestKey={record?.request_key} />}
    />
  );
}

function NodeTechnical({ node, op, requestKey }: { node: OtaNodeStatus | null; op: OtaOperationSummary | null; requestKey?: string | null }) {
  const running = node?.ota_session?.running;
  return (
    <dl className="hw-dl" data-technical>
      {op && (
        <>
          <dt>Phase</dt><dd data-phase>{technicalPhase(op)}</dd>
          <dt>Installation</dt><dd>{op.installation_outcome.replace(/_/g, " ")}</dd>
          <dt>Your hub says</dt><dd>{op.explanation}</dd>
          {op.outcome_class && <><dt>Outcome</dt><dd>{op.outcome_class}{op.outcome_reason ? ` · ${op.outcome_reason}` : ""}</dd></>}
          {op.unknown_reason && <><dt>Why unknown</dt><dd>{op.unknown_reason}</dd></>}
          <dt>Target</dt><dd>{firmwareLabel(op.target_version, op.target_build_hash)}</dd>
          <dt>Target SHA-256</dt><dd className="hw-mono hw-fwsha" data-result-sha>{op.artifact_sha256}</dd>
          <dt>Operation</dt><dd className="hw-mono">{op.operation_id}</dd>
          {requestKey && <><dt>Request key</dt><dd className="hw-mono" data-request-key>{requestKey}</dd></>}
          {op.delivery_status && <><dt>Delivery (transport only)</dt><dd>{op.delivery_status}</dd></>}
        </>
      )}
      {node && (
        <>
          <dt>Node</dt><dd>{node.name ?? node.node_id} · <span className="hw-mono">{node.node_id}</span></dd>
          <dt>Firmware (hub labels)</dt><dd>{firmwareLabel(node.fw_version, node.fw_build_hash)}</dd>
          {running && typeof running.app_sha256 === "string" && <><dt>Running image (node's report)</dt><dd className="hw-mono hw-fwsha">{running.app_sha256}</dd></>}
          <dt>Hub's assessment</dt><dd>{node.ota_eligible ? "can be updated" : node.ota_eligibility.reason_codes.join(", ") || node.ota_blocked_reason || "not eligible"}</dd>
          {node.ota_authority.fenced && <><dt>Hold</dt><dd>{node.ota_authority.fence ?? "fenced"}</dd></>}
        </>
      )}
    </dl>
  );
}

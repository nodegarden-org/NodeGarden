import { MediaRemovalNotice } from "./MediaRemovalNotice";
import { ContextEntry } from "../journal/JournalComposer";
import { watchRemoval, confirmRemoval } from "./removalRequests";
import { identityOf } from "./configurationModel";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { AlertTriangle, Battery, Check, Clock, RefreshCw, ShieldAlert, Signal, WifiOff, X } from "lucide-react";
import type { CommandAcceptedResponse } from "../../api/types";
import type { ActionAvailability, NodeAssessmentResponse, NodeSnapshot } from "../../api/nodeDetail";
import type { NodeCommand } from "../../api/commands";
import { ApiClientError } from "../../api/client";
import { useGardens } from "../../hooks/useGardens";
import { usePatchNode } from "../../hooks/useNodes";
import { useNodeCommands } from "../../hooks/useCommands";
import { useNodeDetailState } from "../../hooks/useNodeDetail";
import { useChannel, useChannelEvent, useConnectionStatus, useNodeRemovedSignal } from "../../providers/useWebSocket";
import { useDraftGuard } from "../../hooks/useDraftGuard";
import { useDsEnvironment } from "../../design-system/context";
import { Breadcrumbs, SpatialLayout } from "../../design-system/layout/AppShell";
import { TechnicalFacts, VisualAnchor } from "../../design-system/product/ObjectViews";
import { useLivingCircuit } from "../../design-system/product/livingCircuit";
import { BoardIllustration } from "../illustrations/Illustration";
import { nodeDestination, nodeView, objectAssessment, type NodeView } from "./detailViewModel";
import { OverviewReadings, Section, StoredCamera } from "./DetailViews";
import { formatRelativeTime } from "../../lib/formatters";
import { useCameraEdit, type CameraEditor } from "./useCameraEdit";
import { CameraTab } from "./CameraTab";
import { ConfigTab } from "./ConfigTab";
import { NodeHeaderActions } from "./NodeHeaderActions";
import { NodeInfoTab } from "./NodeInfoTab";
import { ReadingsTab } from "./ReadingsTab";
import {
  actionWillQueue,
  type NodeTabCapability,
  type NodeTabId,
} from "./nodeDetailModel";
import { presentCompleteness, presentTrust } from "./nodeDetailPresentation";
import "./NodeDetailPage.css";

type FindUiState = {
  accepted: CommandAcceptedResponse | null;
  commandId: string | null;
  queuedIntent: boolean;
  failedToSend: boolean;
} | null;

type ViewCapability = Omit<NodeTabCapability, "id"> & { id: NodeView };
const TAB_LABELS: Record<NodeView, string> = {
  overview: "Overview",
  readings: "Measurements",
  camera: "Camera",
  config: "Configuration",
  "node-info": "Node Info",
};

export default function NodeDetailPage() {
  const { nodeId = "" } = useParams<{ nodeId: string }>();
  return <NodeDetail key={nodeId} nodeId={nodeId} />;
}

function NodeDetail({ nodeId }: { nodeId: string }) {
  const navigate = useNavigate();
  const location = useLocation();
  // Journal links identify the registration, even across a replacement that
  // took place while the grower was looking at the old card.
  const expected = new URLSearchParams(location.search).get("registration");
  const detail = useNodeDetailState(nodeId, expected !== null);
  const verifying = expected !== null && !detail.snapshot.isPaused && !detail.snapshot.isFetchedAfterMount;
  const unavailable = expected !== null && (detail.snapshot.isPaused || detail.snapshot.isError ||
    detail.snapshot.data?.registration_id !== expected || detail.snapshot.data.node_id !== nodeId);
  const cameraEditor = useCameraEdit(location.key, detail.snapshot.data, detail.appliedConfig.data);
  const { data: gardensData } = useGardens();
  const patchNode = usePatchNode();
  const [findState, setFindState] = useState<FindUiState>(null);
  // Only a Find issued in this session needs its command reconciled. Without
  // the gate every Node Detail load asks for a command list nothing reads.
  const findCommands = useNodeCommands(
    nodeId,
    { cmdType: "find", limit: 8 },
    findState?.commandId != null,
  );
  const [focusedTab, setFocusedTab] = useState<NodeView | null>(null);
  const [tabAnnouncement, setTabAnnouncement] = useState("");
  const [renameBase, setRenameBase] = useState<NodeSnapshot | null>(null);
  const renaming = !!renameBase && renameBase.registration_id === detail.snapshot.data?.registration_id;
  const [nameDraft, setNameDraft] = useState("");
  const tabRefs = useRef(new Map<NodeView, HTMLButtonElement>());
  const [receipts, setReceipts] = useState(0);
  const { reducedMotion } = useDsEnvironment();
  const cameraOnly = detail.roster.capabilities.camera.state === "usable" && detail.roster.capabilities.readings.state === "absent";
  // The same frame revokes the previous assessment before it reaches this
  // listener. Receipt feedback needs the connected sensor, not a new verdict.
  const canReceive = useConnectionStatus() === "connected" && detail.snapshot.data?.node_id === nodeId
    && !detail.registrationChanged && detail.roster.capabilities.readings.state === "usable";
  const circuit = useLivingCircuit(receipts, reducedMotion, canReceive);
  useDraftGuard(renaming && nameDraft !== renameBase?.name);

  useChannel("nodes");
  useChannel("alerts");
  useChannelEvent(`data:${nodeId}`, "sensor_reading", (payload) => {
    if (payload.node_id === nodeId && typeof payload.measurement_id === "string" && payload.measurement_id
      && (Number.isFinite(payload.value) || Number.isFinite(payload.raw))) {
      setReceipts(seq => seq + 1);
    }
  });
  useChannel(`commands:${nodeId}`);
  useChannel(`camera:${nodeId}`);
  const registration = detail.snapshot.data?.registration_id;
  useLayoutEffect(() => {
    if (!registration || detail.registrationChanged || unavailable || verifying) return;
    return watchRemoval(nodeId, registration, () => navigate("/nodes", { replace: true }));
  }, [nodeId, registration, detail.registrationChanged, navigate, unavailable, verifying]);
  useNodeRemovedSignal(nodeId, (payload) => {
    // A notification without a registration cannot establish which node left.
    if (typeof payload.registration_id === "string" && payload.registration_id && payload.registration_id === detail.snapshot.data?.registration_id) {
      confirmRemoval(nodeId, payload.registration_id);
    } else {
      void detail.snapshot.refetch();
    }
  });

  useEffect(() => {
    if (!verifying && !unavailable && detail.route.state === "redirect_onboarding") navigate(detail.route.to, { replace: true });
  }, [detail.route, navigate, verifying, unavailable]);

  const capabilitiesResolved = detail.route.state === "detail"
    && !detail.inventory.isPending
    && !(detail.snapshot.data?.config?.applied_revision_status === "known" && detail.appliedConfig.isPending);
  const { readings, camera, config } = detail.roster.capabilities;
  const tabs: ViewCapability[] = [
    { id: "overview", state: "usable", reason_code: null, reason_message: null },
    ...(readings.state === "absent" ? [] : [readings]),
    config,
  ];
  const requested = nodeView(location.pathname, location.search, nodeId);
  const capability = requested === "overview" ? undefined : detail.roster.capabilities[requested];
  const activeTab = capability && capability.state !== "usable" ? "overview" : requested;
  const selected = activeTab === "camera" || activeTab === "node-info" ? "config" : activeTab;

  // Never replace a valid deep link with a decision from a previous
  // registration or from reads straddling an Applied revision change.
  const canNormalize = !verifying && !unavailable && capabilitiesResolved && detail.roster_is_current && !detail.registrationChanged
    && !detail.snapshot.isFetching && !detail.inventory.isFetching && !detail.assessment.isFetching;
  useEffect(() => {
    if (!canNormalize) return;
    // A missing read may recover. Keep its original deep link for retry.
    if (capability?.state === "absent") {
      const normalizedPath = nodeDestination(nodeId, "overview", location.search);
      navigate(normalizedPath, { replace: true, state: location.state });
      queueMicrotask(() => {
        setTabAnnouncement(`${TAB_LABELS[requested]} is no longer available. Overview is now open.`);
        tabRefs.current.get("overview")?.focus();
      });
    }
  }, [canNormalize, capability?.state, location.search, location.state, navigate, nodeId, requested, selected]);

  if (verifying) return <NodeDetailSkeleton />;
  if (unavailable) {
    return <InlineError title="Node unavailable" message="The original registration could not be verified. Return to Journal to review the record."
      onRetry={() => void detail.snapshot.refetch()} />;
  }
  if (detail.route.state === "loading" || detail.route.state === "redirect_onboarding") return <NodeDetailSkeleton />;
  if (detail.route.state === "not_found") return <NodeNotFound onBack={() => navigate("/nodes")} />;
  if (detail.route.state === "error" || !detail.snapshot.data) {
    return <BlockingNodeError error={detail.snapshot.error} onRetry={() => void detail.snapshot.refetch()} />;
  }

  if (detail.registrationChanged) {
    return <InlineError title="Refreshing node identity" message="Waiting for evidence from the same registration." onRetry={() => void Promise.all([
      detail.snapshot.refetch(), detail.inventory.refetch(), detail.assessment.refetch(),
    ])} />;
  }
  const node = detail.snapshot.data;
  const currentFindCommand = findState?.commandId
    ? findCommands.data?.items.find((command) => command.command_id === findState.commandId) ?? null
    : null;
  const findPresentation = presentFindState(findState, currentFindCommand);

  function commitRename() {
    if (!renameBase || !renaming || !detail.livingCurrent) return;
    const name = nameDraft.trim();
    if (!name || name === node.name) { setRenameBase(null); setNameDraft(node.name); return; }
    patchNode.mutate({ nodeId: node.node_id, update: { name, expected_registration_id: node.registration_id, expected_identity: identityOf(renameBase) } }, {
      onSuccess: () => setRenameBase(null),
    });
  }

  function activateTab(tab: ViewCapability) {
    if (tab.state !== "usable") return;
    if (activeTab === tab.id) return;
    navigate(nodeDestination(nodeId, tab.id, location.search), { state: location.state });
  }

  function onTabKeyDown(event: React.KeyboardEvent<HTMLButtonElement>, index: number) {
    if (event.key === "ArrowRight" || event.key === "ArrowLeft" || event.key === "Home" || event.key === "End") {
      event.preventDefault();
      const nextIndex = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : (index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
      const next = tabs[nextIndex];
      setFocusedTab(next.id);
      tabRefs.current.get(next.id)?.focus();
      return;
    }
    if ((event.key === "Enter" || event.key === " ") && tabs[index].state === "usable") {
      event.preventDefault();
      activateTab(tabs[index]);
    }
  }

  const channelCount = detail.inventory.data?.items.length;
  const channels = readings.state === "unavailable" || channelCount === undefined
    ? "Measurements unavailable" : `${channelCount} sensor ${channelCount === 1 ? "channel" : "channels"}`;
  const description = [cameraOnly ? "Camera node · media evidence" : channels, node.board_display_name].filter(Boolean).join(" · ");
  const view = objectAssessment(detail.summary?.living, detail.livingCurrent);
  const base = `/nodes/${encodeURIComponent(nodeId)}`;
  const info = <Link className="detail-link" to={`${base}/node-info`}>Node info and diagnostics</Link>;
  return (
    <SpatialLayout mode="detail" anchorKey={`node:${nodeId}`}
      anchor={<div className="detail-node-anchor nc-node-anchor" data-managed><VisualAnchor name={node.name} size="hero" headingLevel={1} nameId="page-title"
        art="node_generic" description={description} assessment={view}
        illustration={<BoardIllustration node={node} large />} signal={cameraOnly ? undefined : circuit.signal} /></div>}>
      <div className="detail-page">
        <header className="detail-board-head">
          <NodeBreadcrumb node={node} />
          <ContextEntry key={"journal:" + node.registration_id}
            scope={{ type: "node", id: node.node_id, expected_registration_id: node.registration_id }} />
          <NodeHeaderActions key={node.registration_id}
            node={node}
            gardens={gardensData?.items ?? []}
            actions={detail.resource_states.assessment === "current" ? detail.assessment.data?.actions ?? null : null}
            onRename={() => { setNameDraft(node.name); setRenameBase(node); }}
            onFindAccepted={(command) => setFindState({ accepted: command, commandId: command.command_id, queuedIntent: detail.assessment.data ? actionWillQueue(detail.assessment.data.actions.find) : false, failedToSend: false })}
            onFindError={() => setFindState({ accepted: null, commandId: null, queuedIntent: false, failedToSend: true })}
          />
        </header>
        {renaming && (
          <form className="nd-title-edit" onSubmit={event => { event.preventDefault(); commitRename(); }}>
            <input value={nameDraft} onChange={event => setNameDraft(event.target.value)}
              onKeyDown={event => { if (event.key === "Escape") setRenameBase(null); }} aria-label="Node name" autoFocus />
            <button type="submit" className="ng-btn ng-btn--ghost" disabled={patchNode.isPending || !detail.livingCurrent} aria-label="Save name"><Check size={18} /></button>
            <button type="button" className="ng-btn ng-btn--ghost" onClick={() => setRenameBase(null)}>Cancel</button>
            {patchNode.isError && <p role="alert">Could not rename this node.</p>}
          </form>
        )}
        {!detail.livingCurrent && detail.summary && (
          <p className="ngds-helper" role="status">Last evaluated {formatDateTime(detail.summary.generated_at)}. Current assessment unavailable.</p>
        )}
        {activeTab !== "overview" && <Preconditions assessment={detail.assessment.data ?? null} current={detail.livingCurrent} />}
        {(detail.assessment.isError || detail.inventory.isError || detail.appliedConfig.isError || detail.snapshot.isError) && (
          <InlineError title="Refresh failed" message="Some node information is unavailable."
            onRetry={() => void Promise.all([detail.snapshot.refetch(), detail.inventory.refetch(), detail.assessment.refetch(),
              ...(node.config?.applied_revision_status === "known" ? [detail.appliedConfig.refetch()] : [])])} />
        )}

        <MediaRemovalNotice node={node} />
        {node.runtime_mode === "safe_mode" && <SafeModeBlock node={node} assessment={detail.assessment.data} />}
        {detail.reconciliation?.state === "reconciling" && <div className="nd-reconciliation" role="status"><RefreshCw size={17} aria-hidden="true" /><span><strong>Updating node configuration…</strong> Snapshot, Inventory, and Assessment are being reconciled before NodeGarden combines their evidence.</span></div>}
        {findPresentation && <FindStatusBar presentation={findPresentation} onDismiss={() => setFindState(null)} />}

        {!capabilitiesResolved ? <TabSkeleton /> : (
          <>
            <div className="ngds-tablist" role="tablist" aria-label="Node detail sections">
              {tabs.map((tab, index) => {
                const reasonId = `tab-${tab.id}-reason`;
                return (
                  <button
                    key={tab.id}
                    ref={(button) => { if (button) tabRefs.current.set(tab.id, button); else tabRefs.current.delete(tab.id); }}
                    id={`tab-${tab.id}`}
                    className="ngds-tab"
                    type="button"
                    role="tab"
                    tabIndex={(focusedTab ?? selected) === tab.id ? 0 : -1}
                    aria-selected={selected === tab.id}
                    aria-controls={`panel-${tab.id}`}
                    aria-disabled={tab.state === "unavailable"}
                    aria-describedby={tab.reason_message ? reasonId : undefined}
                    onFocus={() => setFocusedTab(tab.id)}
                    onBlur={() => setFocusedTab(null)}
                    onClick={() => activateTab(tab)}
                    onKeyDown={(event) => onTabKeyDown(event, index)}
                  >
                    {TAB_LABELS[tab.id]}
                    {tab.state === "unavailable" && <span> · Unavailable</span>}
                    {tab.reason_message && <span className="nd-visually-hidden" id={reasonId}>{tab.reason_message}</span>}
                  </button>
                );
              })}
            </div>
            <div className="nd-visually-hidden" aria-live="polite">{tabAnnouncement}</div>
            {tabs.filter(tab => tab.id !== selected).map(tab => (
              <div key={tab.id} hidden id={`panel-${tab.id}`} role="tabpanel" aria-labelledby={`tab-${tab.id}`} />
            ))}
            <div className="ngds-tabpanel" role="tabpanel" tabIndex={0} id={`panel-${selected}`} aria-labelledby={`tab-${selected}`}>
              {activeTab === "overview" ? (
                <div className="detail-stack">
                  {readings.state === "usable" && detail.inventory.data && (
                    <OverviewReadings scope={{ kind: "node", id: nodeId }} sources={[{
                      node, inventory: detail.inventory.data, config: detail.appliedConfig.data, current: detail.livingCurrent,
                    }]} />
                  )}
                  {camera.state === "usable" && (
                    <Section title="Camera">
                      <StoredCamera nodeId={nodeId} name={node.name} context="Stored snapshots" />
                    </Section>
                  )}
                  {camera.state === "unavailable" && <p className="ngds-helper">{camera.reason_message}</p>}
                  <Preconditions assessment={detail.assessment.data ?? null} current={detail.livingCurrent} />
                  <NodeFacts node={node} assessment={detail.assessment.data} current={detail.livingCurrent} />
                  <div>{info}</div>
                </div>
              ) : (
                <>
                  {selected === "config" && activeTab !== "config" && (
                    <div className="detail-actions">
                      <Link className="detail-link" to={`${base}/config`}>Configuration</Link>
                      {camera.state === "usable" && activeTab !== "camera" && <Link className="detail-link" to={`${base}/camera`}>Camera</Link>}
                      {activeTab !== "node-info" && info}
                    </div>
                  )}
                  <ActiveTabContent key={node.registration_id} activeTab={activeTab} node={node} detail={detail} cameraEditor={cameraEditor}
                    onOpenTab={(tab) => activateTab(detail.roster.capabilities[tab])} />
                </>
              )}
            </div>
          </>
        )}
      </div>
    </SpatialLayout>
  );
}

function ActiveTabContent({ activeTab, node, detail, cameraEditor, onOpenTab }: { cameraEditor: CameraEditor; activeTab: NodeTabId; node: NodeSnapshot; detail: ReturnType<typeof useNodeDetailState>; onOpenTab: (tab: NodeTabId) => void }) {
  const assessmentActions = detail.resource_states.assessment === "current"
    ? detail.assessment.data?.actions ?? null
    : null;
  if (activeTab === "readings") {
    if (!detail.inventory.data && detail.inventory.isPending) return <LoadingStateBlock message="Loading applied measurement inventory…" />;
    if (!detail.inventory.data) return <InlineError title="Readings unavailable" message="The applied measurement inventory could not be loaded." onRetry={() => void detail.inventory.refetch()} />;
    return <ReadingsTab key={node.registration_id} node={node} config={detail.appliedConfig.data} current={detail.livingCurrent} inventory={detail.inventory.data} inventoryState={detail.resource_states.inventory === "reconciling" ? "reconciling" : detail.resource_states.inventory === "stale_due_to_error" ? "stale_due_to_error" : "current"} onRetryInventory={() => void detail.inventory.refetch()} />;
  }
  // Camera actions follow the Assessment availability only — the tab is mounted
  // exclusively while it is the active tab, so its queries never run on focus.
  if (activeTab === "camera") {
    return (
      <CameraTab
        cameraEditor={cameraEditor}
        node={node}
        actions={assessmentActions}
        appliedRevision={detail.appliedConfig.data ?? null}
      />
    );
  }
  if (activeTab === "config") {
    const appliedIdentity = node.config?.applied_revision_status ?? "unknown";
    const appliedRevisionState = appliedIdentity === "absent"
      ? "absent" as const
      : appliedIdentity === "unknown"
        ? "unknown" as const
        : detail.reconciliation?.state === "reconciling"
          ? "reconciling" as const
          : detail.appliedConfig.isError && detail.appliedConfig.data
            ? "stale_due_to_error" as const
            : detail.appliedConfig.isError
              ? "error" as const
              : detail.appliedConfig.data
                ? "current" as const
                : "loading" as const;
    const assessmentCurrent = detail.resource_states.assessment === "current";
    const inventoryCurrent = detail.resource_states.inventory === "current";
    return (
      <ConfigTab
        cameraEditor={cameraEditor}
        node={node}
        inventory={inventoryCurrent ? detail.inventory.data ?? null : null}
        live={detail.livingCurrent && assessmentCurrent && !detail.snapshot.isError}
        assessment={assessmentCurrent ? detail.assessment.data ?? null : null}
        actions={assessmentCurrent ? detail.assessment.data?.actions ?? null : null}
        appliedRevision={detail.appliedConfig.data ?? null}
        appliedRevisionState={appliedRevisionState}
        onRetryApplied={() => void detail.appliedConfig.refetch()}
      />
    );
  }
  return (
    <NodeInfoTab
      node={node}
      assessment={detail.resource_states.assessment === "current" ? detail.assessment.data ?? null : null}
      actions={assessmentActions}
      snapshotStale={detail.resource_states.snapshot === "stale_due_to_error"}
      appliedRevision={detail.appliedConfig.data ?? null}
      appliedRevisionUnavailable={
        node.config?.applied_revision_status === "known" && !detail.appliedConfig.data
      }
      roster={detail.roster}
      onOpenTab={onOpenTab}
    />
  );
}

function NodeBreadcrumb({ node }: { node: NodeSnapshot }) {
  const garden = node.garden_id && `/gardens/${encodeURIComponent(node.garden_id)}`;
  return <Breadcrumbs items={[
    { label: "Home", href: "/" },
    ...(garden ? [{ label: node.garden_name || node.garden_id!, href: garden }] : []),
    ...(garden && node.system_id ? [{
      label: node.system_name || node.system_id,
      href: `${garden}/systems/${encodeURIComponent(node.system_id)}`,
    }] : []),
    { label: node.name },
  ]} />;
}

function NodeFacts({ node, assessment, current }: { node: NodeSnapshot; assessment?: NodeAssessmentResponse; current: boolean }) {
  const trust = assessment && presentTrust(assessment.trust);
  const completeness = assessment && presentCompleteness(assessment.completeness);
  const c = assessment?.completeness;
  const contact = assessment?.freshness.last_contact_at ?? node.last_seen_at;
  return (
    <TechnicalFacts
      title={`Connection and power · ${node.name}`}
      note={`${current ? "" : "Last known · "}Technical facts, separate from the assessment. An online node can still report a critical reading.`}
      facts={[
        { label: "Connectivity", value: node.connectivity_status },
        { label: "Last contact", value: contact ? formatDateTime(contact) : "Not reported" },
        { label: "Power policy", value: node.power_policy ?? "Not reported" },
        { label: "Instrument trust", value: [trust?.label ?? "Unavailable", trust?.message].filter(Boolean).join(" · ") },
        ...(completeness?.visible ? [{ label: completeness.label, value: completeness.message || "See technical details" }] : []),
      ]}
      details={[
        { label: "Runtime", value: node.runtime_mode ?? "Not reported" },
        { label: "Board", value: node.board_display_name || "Not reported" },
        { label: "Node ID", value: node.node_id, mono: true },
        ...(c ? [{ label: "Measurements", value: `Expected ${c.expected_count} · Reporting ${c.reporting_count} · Never reported ${c.never_reported_count} · Not current ${c.stale_count} · Failed ${c.failed_count} · Unknown ${c.unknown_count}` }] : []),
      ]}
    />
  );
}

function Preconditions({ assessment, current }: { assessment: NodeAssessmentResponse | null; current: boolean }) {
  if (!assessment) {
    return <div className="nd-preconditions"><Precondition icon={<AlertTriangle size={15} />} label="Preconditions unavailable" /></div>;
  }
  const items: React.ReactNode[] = [];
  const freshness = assessment.freshness;
  if (freshness.connectivity_status === "offline") items.push(<Precondition key="freshness" icon={<WifiOff size={15} />} label={`Offline${freshness.last_contact_at ? ` · last contact ${formatRelativeTime(freshness.last_contact_at)}` : ""}`} />);
  else if (freshness.connectivity_status === "stale") items.push(<Precondition key="freshness" icon={<Clock size={15} />} label={`Node is stale${freshness.last_contact_at ? ` · last contact ${formatRelativeTime(freshness.last_contact_at)}` : ""}`} />);
  else if (freshness.connectivity_status === "unknown") items.push(<Precondition key="freshness" icon={<Clock size={15} />} label="Contact status unavailable" />);
  else if (freshness.sleep_phase === "sleeping") items.push(<ExpectedContact key="freshness" timestamp={freshness.next_expected_contact_at} periodic={freshness.sleep_schedule === "expected"} />);

  const signal = assessment.preconditions.signal;
  if (signal.signal_class === "fair" || signal.signal_class === "poor" || signal.signal_class === "unknown") items.push(<Precondition key="signal" icon={<SignalBars signalClass={signal.signal_class} />} label={`Signal ${signal.signal_class}`} />);

  const power = assessment.preconditions.power;
  if (power.power_policy === null) items.push(<Precondition key="power" icon={<Battery size={15} />} label="Power status unavailable" />);
  else {
    const powerFinding = [assessment.trust.primary_reason, ...assessment.trust.reasons].find((reason) => reason?.code === "power_failure_imminent");
    if (powerFinding) items.push(<Precondition key="power" icon={<Battery size={15} />} label={`${powerFinding.message}${power.battery_percent === null ? "" : ` · ${power.battery_percent}%`}`} />);
    else if (power.power_policy === "backup" && power.usb_present === false) items.push(<Precondition key="power" icon={<Battery size={15} />} label={`On backup${power.battery_percent === null ? "" : ` · ${power.battery_percent}%`}`} />);
  }
  if (power.runtime_mode === null) items.push(<Precondition key="runtime" icon={<AlertTriangle size={15} />} label="Runtime information unavailable" />);

  const config = assessment.preconditions.config;
  if (config.sync_status !== "in_sync") items.push(<Precondition key="config" icon={<RefreshCw size={15} />} label={configLabel(config.sync_status, config.reject_reason)} />);
  if (items.length === 0) return null;
  return <div className="nd-preconditions" aria-label="Relevant preconditions">{!current && <small>Last known</small>}{items}</div>;
}

function Precondition({ icon, label }: { icon: React.ReactNode; label: string }) {
  return <span className="nd-precondition">{icon}<span>{label}</span></span>;
}

function ExpectedContact({ timestamp, periodic }: { timestamp: string | null; periodic: boolean }) {
  const [, tick] = useState(0);
  // The label carries seconds, so it has to be re-rendered every second —
  // a 30s tick would show a countdown that is wrong most of the time.
  useEffect(() => { const timer = window.setInterval(() => tick((value) => value + 1), 1_000); return () => window.clearInterval(timer); }, []);
  const label = timestamp ? expectedContactLabel(timestamp) : periodic ? "Sleeping · checks in periodically" : "Sleeping";
  return <Precondition icon={<Clock size={15} />} label={label} />;
}

function SignalBars({ signalClass }: { signalClass: "excellent" | "good" | "fair" | "poor" | "unknown" }) {
  const count = { excellent: 4, good: 3, fair: 2, poor: 1, unknown: 0 }[signalClass];
  return <span className="nd-signal-bars" role="img" aria-label={`${signalClass} signal`}>{[1, 2, 3, 4].map((bar) => <i key={bar} className={bar <= count ? "is-active" : ""} />)}</span>;
}

function SafeModeBlock({ node, assessment }: { node: NodeSnapshot; assessment?: NodeAssessmentResponse }) {
  return <section className="nd-safe-mode" role="alert" aria-labelledby="nd-safe-mode-title"><ShieldAlert size={22} aria-hidden="true" /><div><h2 id="nd-safe-mode-title">Safe mode</h2><p>The node reported safe mode. Normal measurement and device work may be limited while it protects itself.</p>{node.safe_mode_reason_code ? <p>Reported reason: <code>{node.safe_mode_reason_code}</code></p> : <p>The node did not provide a specific reason.</p>}{node.recommended_recovery_action_ids.length > 0 && <div className="nd-recovery-actions"><strong>Recommended recovery</strong>{node.recommended_recovery_action_ids.map((id) => <RecoveryAction key={id} id={id} availability={assessment?.actions[id as keyof NodeAssessmentResponse["actions"]] ?? null} />)}</div>}</div></section>;
}

function RecoveryAction({ id, availability }: { id: string; availability: ActionAvailability | null }) {
  return <span><b>{RECOVERY_LABELS[id] ?? id}</b> · {availability ? availability.availability.replaceAll("_", " ") : "availability unavailable"}{availability?.reason_message ? ` — ${availability.reason_message}` : ""}</span>;
}
const RECOVERY_LABELS: Record<string, string> = { config_push: "Push configuration", ota_update: "Update firmware", enter_on_demand_mode: "Keep awake", enter_sleep_mode: "Sleep" };

function presentFindState(state: FindUiState, command: NodeCommand | null): { phase: "sending" | "queued" | "blinking" | "error"; message: string } | null {
  if (!state) return null;
  if (state.failedToSend) return { phase: "error", message: "Find could not be sent. Check the availability reason and try again." };
  const ack = command?.ack_status ?? state.accepted?.ack_status;
  const delivery = command?.delivery_status ?? state.accepted?.delivery_status;
  if (ack === "started" || ack === "applied" || ack === "already_current") return { phase: "blinking", message: "Blinking now — look for the node with the flashing LED." };
  if (ack === "rejected") return { phase: "error", message: command?.ack_reason ?? "The node rejected Find." };
  if (delivery === "failed" || delivery === "expired" || delivery === "superseded") return { phase: "error", message: command?.failure_reason ?? command?.ack_reason ?? "Find did not complete." };
  if (state.queuedIntent) return { phase: "queued", message: "Queued until contact — the node must check in before Find can be delivered." };
  return { phase: "sending", message: "Sending Find… Waiting for the device acknowledgement." };
}

function FindStatusBar({ presentation, onDismiss }: { presentation: NonNullable<ReturnType<typeof presentFindState>>; onDismiss: () => void }) {
  return <div className={`nd-find nd-find--${presentation.phase}`} role="status"><Signal size={16} aria-hidden="true" /><span>{presentation.message}</span><button type="button" onClick={onDismiss} aria-label="Dismiss Find status"><X size={15} /></button></div>;
}

function TabSkeleton() { return <div className="nd-tab-skeleton" aria-label="Loading node capabilities"><span /><span /><span /></div>; }
function LoadingStateBlock({ message }: { message: string }) { return <div className="nd-inline-state" role="status"><span className="nd-state-spinner" /> <strong>{message}</strong></div>; }
function InlineError({ title, message, onRetry }: { title: string; message: string; onRetry: () => void }) { return <div className="nd-inline-state nd-inline-state--error" role="alert"><strong>{title}</strong><span>{message}</span><button type="button" onClick={onRetry}>Retry</button></div>; }
function NodeDetailSkeleton() { return <div className="page nd-page nd-skeleton" aria-label="Loading node detail"><div className="nd-skeleton-line nd-skeleton-line--short" /><div className="nd-skeleton-title" /><div className="nd-skeleton-panel" /><div className="nd-skeleton-tabs" /></div>; }
function NodeNotFound({ onBack }: { onBack: () => void }) { return <div className="nd-blocking-state"><AlertTriangle size={28} aria-hidden="true" /><h1>Node not found</h1><p>This node does not exist or is no longer registered with this hub.</p><button type="button" onClick={onBack}>Back to Nodes</button></div>; }
function BlockingNodeError({ error, onRetry }: { error: unknown; onRetry: () => void }) { return <div className="nd-blocking-state" role="alert"><AlertTriangle size={28} aria-hidden="true" /><h1>Node detail unavailable</h1><p>{error instanceof ApiClientError ? error.message : "The node snapshot could not be loaded."}</p><button type="button" onClick={onRetry}>Retry</button></div>; }

function configLabel(status: NodeAssessmentResponse["preconditions"]["config"]["sync_status"], rejectReason: string | null): string { if (status === "pending_delivery") return "Config pending delivery"; if (status === "pending_ack") return "Config awaiting acknowledgement"; if (status === "rejected") return `Config rejected${rejectReason ? ` · ${rejectReason}` : ""}`; if (status === "no_config") return "No applied config"; return "Config status unavailable"; }
function expectedContactLabel(timestamp: string): string { const seconds = Math.floor((new Date(timestamp).getTime() - Date.now()) / 1000); if (seconds <= 0) return "Sleeping · expected now"; const hours = Math.floor(seconds / 3600); const minutes = Math.floor((seconds % 3600) / 60); const remainder = seconds % 60; const clock = hours > 0 ? `${hours}:${String(minutes).padStart(2, "0")}:${String(remainder).padStart(2, "0")}` : `${minutes}:${String(remainder).padStart(2, "0")}`; return `Sleeping · next check-in expected in ${clock}`; }
function formatDateTime(iso: string): string { return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }); }

import { ContextEntry } from "../journal/JournalComposer";
import { useMemo, useRef, useState } from "react";
import { Plus } from "lucide-react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Breadcrumbs, SpatialLayout } from "../../design-system/layout/AppShell";
import { Tabs } from "../../design-system/primitives/Tabs";
import { ObjectCard, VisualAnchor } from "../../design-system/product/ObjectViews";
import { BoardIllustration, Illustration, IllustrationPicker } from "../illustrations/Illustration";
import { objectAssessment } from "../nodes/detailViewModel";
import { Section, StoredCamera } from "../nodes/DetailViews";
import { ScopeReadings } from "./ScopeReadings";
import type { GardenHealthNode } from "../../api/gardenHealth";
import { useDraftGuard } from "../../hooks/useDraftGuard";
import { ApiClientError } from "../../api/client";
import type { GardenListItem } from "../../api/types";
import { ErrorState } from "../../components/ErrorState";
import { LoadingState } from "../../components/LoadingState";
import { useAlertRules } from "../../hooks/useAlerts";
import { useLivingCurrent } from "../../hooks/useLivingCurrent";
import { useGardenHealth } from "../../hooks/useGardenHealth";
import {
  useCreateSystem,
  useDeleteGarden,
  useDeleteSystem,
  useGarden,
  useGardens,
  usePatchGarden,
} from "../../hooks/useGardens";
import { useNode, useNodes, usePatchNode } from "../../hooks/useNodes";
import { useChannel } from "../../providers/useWebSocket";
import { RuleScopeDialog } from "../alerts/RuleScopeDialog";
import { ActionsMenu } from "./ActionsMenu";
import {
  Dialog as DialogShell,
  GardenDeleteDialog,
  SystemDeleteDialog,
  type MoveProgress,
} from "./DeleteDialogs";
import { SystemActions, SystemCard } from "./SystemCard";
import {
  cameraCandidate,
  countCopy,
  type NodeRowModel,
  createGardenDetailModel,
  errorText,
  type NodeAvailability,
} from "./gardenDetailModel";
import { GardenArrival } from "../onboarding/GardenArrival";
import "./GardenDetailPage.css";

export default function GardenDetailPage() {
  const { gardenId = "", systemId } = useParams();
  // A dialog, mutation error or draft belongs to exactly one destination.
  return <>{!systemId && <GardenArrival key={gardenId} gardenId={gardenId}/>}<GardenDetail key={JSON.stringify([gardenId, systemId])} gardenId={gardenId} systemId={systemId} /></>;
}

function GardenDetail({ gardenId, systemId }: { gardenId: string; systemId?: string }) {
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const readings = params.get("tab") === "readings";
  function selectTab(tab: string) {
    const next = new URLSearchParams(params);
    if (tab === "overview") next.delete("tab");
    else next.set("tab", tab);
    setParams(next, { state: location.state, preventScrollReset: true });
  }
  const navigate = useNavigate();

  // The three reads of this page. Each keeps its own failure boundary.
  const gardenQuery = useGarden(gardenId);
  const healthQuery = useGardenHealth();
  const nodesQuery = useNodes({ gardenId });
  const current = useLivingCurrent(healthQuery, gardenQuery);

  const gardensQuery = useGardens();
  const patchGarden = usePatchGarden();
  const deleteGarden = useDeleteGarden();
  const createSystem = useCreateSystem();
  const deleteSystem = useDeleteSystem();
  const patchNode = usePatchNode();

  const [dialog, setDialog] = useState<
    | { kind: "rename" | "description" | "new-system" | "delete-garden" | "rules" }
    | { kind: "delete-system"; systemId: string; systemName: string }
    | null
  >(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [moveProgress, setMoveProgress] = useState<MoveProgress | null>(null);
  const menuTriggerRef = useRef<HTMLButtonElement>(null);

  useChannel("nodes");
  useChannel("alerts");

  const nodeAvailability: NodeAvailability = nodesQuery.error
    ? "unavailable"
    : nodesQuery.isLoading ? "pending" : "ready";
  const nodes = useMemo(() => (nodesQuery.data?.items ?? []).filter(node => node.garden_id === gardenId),
    [gardenId, nodesQuery.data?.items]);
  const health = healthQuery.data?.gardens.find((garden) => garden.garden_id === gardenId);

  const model = useMemo(
    () => gardenQuery.data
      ? createGardenDetailModel(gardenQuery.data, health, nodes, nodeAvailability, current)
      : null,
    [gardenQuery.data, health, nodes, nodeAvailability, current],
  );

  // Garden topology carries the page structure — without it there is no page.
  if (gardenQuery.isLoading) return <LoadingState message="Loading garden…" />;
  if (gardenQuery.error) {
    if (gardenQuery.error instanceof ApiClientError && gardenQuery.error.kind === "not_found") {
      return <ErrorState error={new Error("This garden does not exist.")} onRetry={() => navigate("/")} />;
    }
    if (!gardenQuery.data) return <ErrorState error={gardenQuery.error} onRetry={() => void gardenQuery.refetch()} />;
  }
  // A failed background refresh must not unmount a draft. Withhold
  // destructive actions until the topology has been read successfully.
  const stale = gardenQuery.isError;
  const garden = gardenQuery.data;
  if (!garden || !model) return null;

  const gardenHref = `/gardens/${encodeURIComponent(gardenId)}`;
  const system = model.systems.find(item => item.systemId === systemId);
  if (garden.garden_id !== gardenId || (systemId !== undefined && !system)) {
    return <ErrorState error={new Error("This system does not belong to this garden.")} onRetry={() => void gardenQuery.refetch()} />;
  }
  const section = system ? health?.systems.find(item => item.system_id === systemId) : undefined;
  const scopeHealth = system ? section : health;
  const rows = system ? system.nodes : model.gardenWideNodes;
  const name = system?.name ?? garden.name;
  const cameraId = system ? system.cameraNodeId : cameraCandidate(null, nodes, nodeAvailability);
  const camera = rows.find(row => row.nodeId === cameraId && row.cameraHref);
  const addNode = `/onboarding?garden_id=${encodeURIComponent(gardenId)}`;
  const axes = system?.axes ?? model.header.axes;
  const sourceId = axes.healthReason?.nodeId ?? axes.completenessReason?.nodeId;
  const source = garden.nodes.find(node => node.node_id === sourceId
    && (!system || node.system_id === system.systemId) && node.provisioning_state === "provisioned");
  const otherGardens: GardenListItem[] = (gardensQuery.data?.items ?? [])
    .filter((item) => item.garden_id !== gardenId);

  async function moveNodesAndDelete(targetGardenId: string) {
    setActionError(null);
    const movable = garden!.nodes.map((node) => node.node_id);
    let moved = 0;
    for (const nodeId of movable) {
      try {
        // The existing node PATCH is the integrity boundary; no bulk endpoint
        // is introduced, and system assignments are never recreated by name.
        await patchNode.mutateAsync({
          nodeId,
          update: { garden_id: targetGardenId, system_id: null },
        });
        moved += 1;
      } catch (error) {
        setMoveProgress({ moved, remaining: movable.length - moved, error: errorText(error, "") });
        setActionError(errorText(error, "Some nodes could not be moved. This garden was kept."));
        return;
      }
    }
    setMoveProgress({ moved, remaining: 0, error: null });
    deleteGarden.mutate(gardenId, {
      onSuccess: () => navigate("/"),
      onError: (error) => setActionError(errorText(error, "Could not delete this garden.")),
    });
  }

  const systemById = new Map(garden.systems.map(item => [item.system_id, item]));
  const overview = (
    <div className="detail-stack">
      {system ? (
        <ScopeReadings garden={garden} systemId={system.systemId} overview />
      ) : model.emptyState ? (
        <Section title={model.emptyState.headline} note={model.emptyState.supporting ?? undefined}>
          <div className="detail-actions">
            <Link className="detail-link" to={addNode}><Plus size={15} aria-hidden="true" /> Add your first node</Link>
            <button type="button" className="ng-btn ng-btn--ghost" disabled={stale} onClick={() => setDialog({ kind: "new-system" })}>
              New system
            </button>
          </div>
        </Section>
      ) : model.systems.length > 0 && (
        <Section title="Systems">
          <div className="detail-cards" data-layout="row">
            {model.systems.map(item => (
              <SystemCard key={item.systemId} system={item} gardenId={gardenId}
                current={current} imageId={systemById.get(item.systemId)?.image_id}
                health={health?.systems.find(entry => entry.system_id === item.systemId)} />
            ))}
          </div>
        </Section>
      )}
      {(system || rows.length > 0) && (
        <Section title={system ? "Nodes" : "Direct garden nodes"}
          note={system ? undefined : "Assigned to the Garden without a System. Their placement and coverage are not implied."}>
          {system?.emptyState && (
            <div>
              <p>{system.emptyState.headline}</p>
              <p className="ngds-helper">{system.emptyState.supporting}</p>
              {system.emptyState.action === "add-node" && (
                <Link className="detail-link" to={`${addNode}&system_id=${encodeURIComponent(system.systemId)}`}>Add node</Link>
              )}
            </div>
          )}
          <div className="detail-cards" data-layout={system ? undefined : "row"}>
            {rows.map(row => (
              <NodeCard key={row.nodeId} row={row} current={current} gardenId={gardenId} systemId={systemId}
                context={system?.name ?? `${garden.name} · direct node`}
                health={(system ? section?.nodes : health?.unassigned_nodes)?.find(item => item.node_id === row.nodeId)} />
            ))}
          </div>
        </Section>
      )}
      {camera && <CameraSection key={camera.nodeId} row={camera} gardenId={gardenId} systemId={systemId} />}
      {nodesQuery.error && <ErrorState error={nodesQuery.error} onRetry={() => void nodesQuery.refetch()} />}
    </div>
  );
  return (
    <SpatialLayout mode="detail" anchorKey={system ? `system:${system.systemId}` : `garden:${gardenId}`}
      anchor={<VisualAnchor name={name} size="hero" headingLevel={1} nameId="page-title"
        art={system ? "raised_bed" : "garden_soil"}
        illustration={stale ? <Illustration kind={system ? "system" : "garden"} large
          imageId={system ? systemById.get(system.systemId)?.image_id : garden.image_id} /> :
          <IllustrationPicker gardenId={gardenId} systemId={systemId} onError={setActionError}
          imageId={system ? systemById.get(system.systemId)?.image_id : garden.image_id} />}
        description={system ? `System in ${garden.name} · ${countCopy(system.nodeCount, "node")}` : garden.description ?? undefined}
        assessment={objectAssessment(scopeHealth?.living, current)}>
        {source && current && (
          <Link className="detail-link" to={scopeHealth?.living?.node_id === source.node_id && scopeHealth.living.measurement_id
            ? `/nodes/${encodeURIComponent(source.node_id)}/readings?focus=${encodeURIComponent(scopeHealth.living.measurement_id)}`
            : `/nodes/${encodeURIComponent(source.node_id)}`}>Open {source.name || source.node_id}</Link>
        )}
      </VisualAnchor>}>
      <div className="detail-page">
        <header className="detail-board-head">
          <Breadcrumbs items={[
            { label: "Home", href: "/" },
            { label: garden.name, href: system ? gardenHref : undefined },
            ...(system ? [{ label: system.name }] : []),
          ]} />
          <ContextEntry scope={system ? { type: "system", id: system.systemId } : { type: "garden", id: gardenId }} />
          {system ? (
            <SystemActions stale={stale} gardenId={gardenId} system={system}
              onDelete={() => setDialog({ kind: "delete-system", systemId: system.systemId, systemName: system.name })} />
          ) : !stale && (
            <ActionsMenu
              label={`Actions for ${garden.name}`}
              triggerRef={menuTriggerRef}
              actions={[
                { label: "Rename", onSelect: () => setDialog({ kind: "rename" }) },
                { label: "Edit description", onSelect: () => setDialog({ kind: "description" }) },
                { label: "New system", onSelect: () => setDialog({ kind: "new-system" }) },
                { label: "Add node", onSelect: () => navigate(addNode) },
                { label: "Alert rules…", onSelect: () => setDialog({ kind: "rules" }) },
                { label: "Delete garden", onSelect: () => setDialog({ kind: "delete-garden" }), danger: true },
              ]}
            />
          )}
        </header>
        {stale && <ErrorState error={gardenQuery.error} onRetry={() => void gardenQuery.refetch()} />}
        {actionError && !dialog && <p className="gd-page-error" role="alert">{actionError}</p>}
        {healthQuery.isLoading ? <p role="status">Checking assessment…</p> : (!scopeHealth || healthQuery.error) && (
          <div className="gd-axes-error" role="alert">
            <p>{scopeHealth ? "Refresh failed. Showing last known facts." : "Health and completeness are unavailable."}</p>
            <button type="button" className="ng-btn ng-btn--ghost" onClick={() => void healthQuery.refetch()}>Retry</button>
          </div>
        )}
        <Tabs label={`${name} views`} selectedId={readings ? "readings" : "overview"} onSelect={selectTab} tabs={[
          { id: "overview", label: "Overview", content: readings ? null : overview },
          { id: "readings", label: "Measurements", content: readings ? <ScopeReadings garden={garden} systemId={systemId} /> : null },
        ]} />
      </div>

      {dialog?.kind === "rules" && (
        <RuleScopeDialog
          context={{ scopeType: "garden", scopeId: gardenId, gardenId, label: garden.name }}
          onClose={() => setDialog(null)}
          returnFocusRef={menuTriggerRef}
        />
      )}

      {dialog?.kind === "rename" && (
        <TextFieldDialog
          title={`Rename ${garden.name}`}
          fieldLabel="Garden name"
          initial={garden.name}
          confirmLabel="Save"
          pending={patchGarden.isPending}
          onSubmit={async (value) => {
            if (stale) throw new Error("Refresh the garden before saving.");
            const name = value.trim();
            if (!name) throw new Error("Garden name cannot be empty.");
            await patchGarden.mutateAsync({ gardenId, update: { name } });
          }}
          onClose={() => setDialog(null)}
        />
      )}

      {dialog?.kind === "description" && (
        <TextFieldDialog
          title="Edit description"
          fieldLabel="Description"
          initial={garden.description ?? ""}
          confirmLabel="Save"
          multiline
          pending={patchGarden.isPending}
          onSubmit={async (value) => {
            if (stale) throw new Error("Refresh the garden before saving.");
            // Whitespace-only input is stored as null, not as a blank string.
            const description = value.trim() ? value.trim() : null;
            await patchGarden.mutateAsync({ gardenId, update: { description } });
          }}
          onClose={() => setDialog(null)}
        />
      )}

      {dialog?.kind === "new-system" && (
        <TextFieldDialog
          title="New system"
          fieldLabel="System name"
          initial=""
          confirmLabel="Create"
          pending={createSystem.isPending}
          onSubmit={async (value) => {
            if (stale) throw new Error("Refresh the garden before saving.");
            const name = value.trim();
            if (!name) throw new Error("System name cannot be empty.");
            await createSystem.mutateAsync({ gardenId, name });
          }}
          onClose={() => setDialog(null)}
        />
      )}

      {!stale && dialog?.kind === "delete-garden" && (
        <GardenDeleteDialog
          gardenName={garden.name}
          nodeCount={garden.nodes.length}
          otherGardens={otherGardens}
          moveProgress={moveProgress}
          pending={patchNode.isPending || deleteGarden.isPending}
          error={actionError}
          onMoveAndDelete={(target) => void moveNodesAndDelete(target)}
          onDelete={() => deleteGarden.mutate(gardenId, {
            onSuccess: () => navigate("/"),
            onError: (error) => setActionError(errorText(error, "Could not delete this garden.")),
          })}
          onClose={() => {
            setDialog(null);
            setMoveProgress(null);
            setActionError(null);
          }}
        />
      )}

      {!stale && dialog?.kind === "delete-system" && (
        <SystemDeletePreflight
          systemId={dialog.systemId}
          systemName={dialog.systemName}
          nodes={garden.nodes.filter((node) => node.system_id === dialog.systemId)}
          pending={deleteSystem.isPending}
          error={actionError}
          onConfirm={() => deleteSystem.mutate(
            { gardenId, systemId: dialog.systemId },
            {
              onSuccess: () => { setDialog(null); setActionError(null); navigate(gardenHref, { replace: true }); },
              onError: (error) => setActionError(errorText(error, "Could not delete this system.")),
            },
          )}
          onClose={() => { setDialog(null); setActionError(null); }}
        />
      )}
    </SpatialLayout>
  );
}

function NodeCard({ row, current, context, gardenId, systemId, health }: {
  row: NodeRowModel;
  current: boolean;
  context: string;
  gardenId: string;
  systemId?: string;
  health?: GardenHealthNode;
}) {
  // Only a snapshot carries the board identity source.
  const { data } = useNode(row.nodeId);
  const node = data?.node_id === row.nodeId && data.garden_id === gardenId && data.system_id === (systemId ?? null)
    ? data : undefined;
  const setup = row.href.startsWith("/onboarding/");
  return (
    <ObjectCard layout={systemId ? "stacked" : "row"} illustration={<BoardIllustration node={node} />} object={{
      id: row.nodeId, name: row.name, kind: "node", art: "node_generic", href: row.href,
      context: row.role ? `${context} · ${row.role}` : context,
      assessment: setup ? { state: "not_assessed", reason: "Continue setup" } : objectAssessment(health?.living, current),
      preview: row.connectivity ? { label: "Connectivity", value: row.connectivity } : undefined,
    }} />
  );
}

function CameraSection({ row, gardenId, systemId }: { row: NodeRowModel; gardenId: string; systemId?: string }) {
  const { data: node } = useNode(row.nodeId);
  if (node?.node_id !== row.nodeId || node.garden_id !== gardenId || node.system_id !== (systemId ?? null)
    || node.provisioning_state !== "provisioned" || !node.camera_configured) return null;
  return (
    <Section title={systemId ? "System camera" : "Garden camera"}>
      <StoredCamera nodeId={row.nodeId} name={row.name} context={systemId ? "System · stored snapshots" : "Garden direct · stored snapshots"} />
    </Section>
  );
}

/**
 * Direct system rules only — inherited global, garden and node rules are not
 * counted, because the delete transaction removes exactly the direct ones.
 */
function SystemDeletePreflight({ systemId, systemName, nodes, pending, error, onConfirm, onClose }: {
  systemId: string;
  systemName: string;
  nodes: Parameters<typeof SystemDeleteDialog>[0]["nodes"];
  pending: boolean;
  error: string | null;
  onConfirm: () => void;
  onClose: () => void;
}) {
  const rulesQuery = useAlertRules({ scopeType: "system", scopeId: systemId });
  return (
    <SystemDeleteDialog
      systemName={systemName}
      nodes={nodes}
      directRules={rulesQuery.data?.items ?? []}
      rulesUnavailable={Boolean(rulesQuery.error) || rulesQuery.isLoading}
      pending={pending}
      error={error}
      onConfirm={onConfirm}
      onClose={onClose}
    />
  );
}

function TextFieldDialog({ title, fieldLabel, initial, confirmLabel, pending, multiline, onSubmit, onClose }: {
  title: string;
  fieldLabel: string;
  initial: string;
  confirmLabel: string;
  pending: boolean;
  multiline?: boolean;
  onSubmit: (value: string) => Promise<unknown>;
  onClose: () => void;
}) {
  const [value, setValue] = useState(initial);
  useDraftGuard(value !== initial);
  const [error, setError] = useState<string | null>(null);

  async function submit() {
    setError(null);
    try {
      await onSubmit(value);
      onClose();
    } catch (submitError) {
      // A validation or conflict error stays on the open editor.
      setError(errorText(submitError, submitError instanceof Error
        ? submitError.message
        : "Could not save this change."));
    }
  }

  return (
    <DialogShell
      title={title}
      onClose={onClose}
      footer={(
        <>
          <button type="button" className="ng-btn ng-btn--ghost" onClick={onClose}>Cancel</button>
          <button type="button" className="ng-btn ng-btn--primary" onClick={() => void submit()} disabled={pending}>
            {pending ? "Saving…" : confirmLabel}
          </button>
        </>
      )}
    >
      <label className="gd-dialog-field">
        <span>{fieldLabel}</span>
        {multiline
          ? <textarea value={value} rows={4} onChange={(event) => setValue(event.target.value)} />
          : <input value={value} onChange={(event) => setValue(event.target.value)} onKeyDown={(event) => {
            if (event.key === "Enter") void submit();
          }} />}
      </label>
      {error && <p className="gd-inline-error" role="alert">{error}</p>}
    </DialogShell>
  );
}

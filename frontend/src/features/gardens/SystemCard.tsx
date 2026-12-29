import { useRef, useState } from "react";
import { Check, X } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { ApiClientError } from "../../api/client";
import type { GardenHealthSystem } from "../../api/gardenHealth";
import { ObjectCard } from "../../design-system/product/ObjectViews";
import { useDraftGuard } from "../../hooks/useDraftGuard";
import { useNodeDetailState } from "../../hooks/useNodeDetail";
import { useChannel } from "../../providers/useWebSocket";
import { alertThresholdLabel } from "../alerts/alertEpisodePresentation";
import { presentReading } from "../nodes/nodeDetailPresentation";
import { usePatchSystem } from "../../hooks/useGardens";
import { RuleScopeDialog } from "../alerts/RuleScopeDialog";
import { Illustration } from "../illustrations/Illustration";
import { objectAssessment } from "../nodes/detailViewModel";
import { ActionsMenu } from "./ActionsMenu";
import { countCopy, type SystemCardModel } from "./gardenDetailModel";

function addNodeHref(gardenId: string, system: SystemCardModel) {
  return `/onboarding?garden_id=${encodeURIComponent(gardenId)}&system_id=${encodeURIComponent(system.systemId)}`;
}

type CardProps = {
  gardenId: string;
  system: SystemCardModel;
  health?: GardenHealthSystem;
  current: boolean;
  imageId?: string | null;
};

export function SystemCard(props: CardProps) {
  const living = props.health?.living;
  const nodeId = living?.node_id;
  if (living?.open_alert_count && nodeId && living.measurement_id && props.system.nodes.some(row => row.nodeId === nodeId)) {
    return <EpisodeCard {...props} nodeId={nodeId} measurementId={living.measurement_id} />;
  }
  return <SystemSummary {...props} />;
}

/** Only the episode behind the Hub's reason can supply a preview. */
function EpisodeCard({ nodeId, measurementId, ...props }: CardProps & { nodeId: string; measurementId: string }) {
  const { snapshot, inventory, livingCurrent, registrationChanged } = useNodeDetailState(nodeId);
  useChannel(`data:${nodeId}`);
  const node = snapshot.data;
  const readings = inventory.data;
  const item = node?.node_id === nodeId && node.system_id === props.system.systemId && node.garden_id === props.gardenId
    && node.provisioning_state === "provisioned" && !registrationChanged && !!node.registration_id
    && node.registration_id === readings?.registration_id && readings.applied_version === node.config?.applied_version
    ? readings.items.find(item => item.measurement_id === measurementId) : undefined;
  const episode = item && presentReading(item, nodeId, livingCurrent).episodes[0];
  if (!item || !episode || !Number.isFinite(episode.trigger_value)) return <SystemSummary {...props} />;
  const preview = {
    label: `${item.display_name} · ${props.current && livingCurrent ? "Last trigger" : "Last known trigger"}`,
    value: [`${episode.trigger_value}${item.unit ? " " + item.unit : ""}`,
      alertThresholdLabel(episode.threshold_context, item.unit)].filter(Boolean).join(" · "),
  };
  return <SystemSummary {...props} preview={preview} />;
}

function SystemSummary({ gardenId, system, health, current, imageId, preview }: CardProps & {
  preview?: { label: string; value: string };
}) {
  const coverage = health?.completeness;
  const channels = current && coverage && coverage.unknown_node_coverage_count === 0
    ? countCopy(coverage.expected_measurement_count, "channel") : null;
  const empty = system.emptyState;
  const card = (
    <ObjectCard layout="row" illustration={<Illustration kind="system" imageId={imageId} />} object={{
      id: system.systemId, name: system.name, kind: "system", art: "raised_bed",
      context: [countCopy(system.nodeCount, "node"), channels].filter(Boolean).join(" · "),
      href: `/gardens/${encodeURIComponent(gardenId)}/systems/${encodeURIComponent(system.systemId)}`,
      assessment: empty
        ? { state: "not_assessed", reason: [empty.headline, empty.supporting].filter(Boolean).join(" · ") }
        : objectAssessment(health?.living, current),
      preview,
    }} />
  );
  return empty?.action === "add-node"
    ? <div>{card}<Link className="detail-link" to={addNodeHref(gardenId, system)}>Add node</Link></div>
    : card;
}

/** Keep management at the object's own destination. */
export function SystemActions({ gardenId, system, onDelete, stale }: {
  stale: boolean;
  gardenId: string;
  system: SystemCardModel;
  onDelete: () => void;
}) {
  const [renaming, setRenaming] = useState(false);
  const [rulesOpen, setRulesOpen] = useState(false);
  const menuTriggerRef = useRef<HTMLButtonElement>(null);
  const navigate = useNavigate();
  return (
    <>
      {!stale && <ActionsMenu
        label={`Actions for ${system.name}`}
        triggerRef={menuTriggerRef}
        actions={[
          { label: "Rename", onSelect: () => setRenaming(true) },
          { label: "Add node", onSelect: () => navigate(addNodeHref(gardenId, system)) },
          { label: "Alert rules…", onSelect: () => setRulesOpen(true) },
          { label: "Delete system", onSelect: onDelete, danger: true },
        ]}
      />}
      {renaming && (
        <SystemRename stale={stale} gardenId={gardenId} systemId={system.systemId}
          name={system.name} onDone={() => { setRenaming(false); menuTriggerRef.current?.focus(); }} />
      )}
      {rulesOpen && (
        <RuleScopeDialog
          context={{
            scopeType: "system",
            scopeId: system.systemId,
            systemId: system.systemId,
            gardenId,
            label: system.name,
          }}
          onClose={() => setRulesOpen(false)}
          returnFocusRef={menuTriggerRef}
        />
      )}
    </>
  );
}

function SystemRename({ gardenId, systemId, name, onDone, stale }: {
  stale: boolean;
  gardenId: string;
  systemId: string;
  name: string;
  onDone: () => void;
}) {
  const patchSystem = usePatchSystem();
  const [draft, setDraft] = useState(name);
  const [error, setError] = useState<string | null>(null);

  useDraftGuard(draft !== name);

  function save() {
    if (stale) return;
    const next = draft.trim();
    if (!next) {
      setError("System name cannot be empty.");
      return;
    }
    if (next === name) return onDone();
    setError(null);
    patchSystem.mutate({ gardenId, systemId, name: next }, {
      onSuccess: onDone,
      // A 409 or any other rename failure stays visible on this exact card.
      onError: (mutationError) => setError(
        mutationError instanceof ApiClientError
          ? mutationError.message
          : "Could not rename this system.",
      ),
    });
  }

  return (
    <div className="gd-rename">
      <input
        value={draft}
        aria-label={`Rename ${name}`}
        autoFocus
        onChange={(event) => setDraft(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter") save();
          if (event.key === "Escape") onDone();
        }}
      />
      <button type="button" className="ng-btn ng-btn--primary" onClick={save} disabled={stale || patchSystem.isPending} aria-label="Save system name">
        <Check size={14} aria-hidden="true" />
      </button>
      <button type="button" className="ng-btn ng-btn--ghost" onClick={onDone} aria-label="Cancel rename">
        <X size={14} aria-hidden="true" />
      </button>
      {error && <p className="gd-inline-error" role="alert">{error}</p>}
    </div>
  );
}

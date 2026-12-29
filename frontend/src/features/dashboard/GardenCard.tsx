import {
  AlertTriangle,
  Check,
  ChevronRight,
  CircleHelp,
  Clock3,
  Plus,
} from "lucide-react";
import type { KeyboardEvent } from "react";
import { formatRelativeTime } from "../../lib/formatters";
import type { OverviewGardenModel } from "./dashboardModels";
import { isGardenCardActivationKey } from "./gardenCardInteraction";

type GardenCardProps = {
  garden: OverviewGardenModel;
  onOpen: () => void;
  onAddNode?: () => void;
  firstReadingReceived?: boolean;
};

export function GardenCard({
  garden,
  onOpen,
  onAddNode,
  firstReadingReceived = false,
}: GardenCardProps) {
  function openFromKeyboard(event: KeyboardEvent<HTMLElement>) {
    if (event.target !== event.currentTarget) return;
    if (isGardenCardActivationKey(event.key)) {
      event.preventDefault();
      onOpen();
    }
  }

  const primaryLine = gardenPrimaryLine(garden);
  const isDormant = garden.state === "dormant";
  const celebrate = firstReadingReceived && !garden.historical && garden.state === "steady";

  return (
    <article
      className={`gcard gcard--${garden.state}${celebrate ? " gcard--arrival" : ""}`}
      {...(!isDormant ? {
        role: "link",
        tabIndex: 0,
        onClick: onOpen,
        onKeyDown: openFromKeyboard,
        "aria-label": `Open ${garden.name} garden details`,
      } : {})}
    >
      <div className="gcard__top">
        <h3 className="gcard__name">{garden.name}</h3>
        <span className={`overview-pill overview-pill--${garden.state}`}>
          {celebrate && <Check size={12} aria-hidden="true" />}
          {garden.state === "waiting" && (
            <span className="gcard__waiting-dot" aria-hidden="true" />
          )}
          {garden.state === "readings-unavailable" && <CircleHelp size={12} aria-hidden="true" />}
          {garden.pill}
        </span>
      </div>

      {celebrate && (
        <div className="gcard__arrival" role="status">
          <Check size={16} aria-hidden="true" />
          First reading received — your garden is live.
        </div>
      )}

      {primaryLine && (
        <div className={`gcard__reason gcard__reason--${garden.state}`}>
          <ReasonIcon state={garden.state} />
          <span>{primaryLine}</span>
        </div>
      )}

      {garden.alerts && <span className="gcard__completeness">{garden.alerts}</span>}

      {garden.completenessReason && (
        <div className="gcard__completeness">
          <Clock3 size={13} aria-hidden="true" />
          <span>{garden.completenessReason}</span>
        </div>
      )}

      <div className="gcard__footer">
        {isDormant && onAddNode ? (
          <button
            className="ng-btn ng-btn--secondary gcard__add-node"
            type="button"
            onClick={onAddNode}
          >
            <Plus size={15} aria-hidden="true" /> Add node
          </button>
        ) : (
          <span className="gcard__freshness">{freshnessCopy(garden)}</span>
        )}
        {!isDormant && (
          <ChevronRight size={16} className="gcard__arrow" aria-hidden="true" />
        )}
      </div>
    </article>
  );
}

function ReasonIcon({ state }: { state: OverviewGardenModel["state"] }) {
  if (state === "warning" || state === "critical") {
    return <AlertTriangle size={13} aria-hidden="true" />;
  }
  if (state === "readings-unavailable") {
    return <CircleHelp size={13} aria-hidden="true" />;
  }
  return <Clock3 size={13} aria-hidden="true" />;
}

function gardenPrimaryLine(garden: OverviewGardenModel): string | null {
  switch (garden.state) {
    case "steady":
      return null;
    case "warning":
    case "critical":
    case "readings-unavailable":
      return garden.healthReason;
    case "waiting":
      if (garden.provisionedNodeCount > 1) {
        return `${garden.provisionedNodeCount} nodes are provisioned — waiting for their first readings…`;
      }
      return `${garden.waitingNodeName ?? "Your node"} is provisioned — waiting for its first reading…`;
    case "dormant":
      return "This garden is waiting for its first node to bring it to life.";
  }
}

function freshnessCopy(garden: OverviewGardenModel): string {
  if (garden.state === "waiting") {
    if (garden.provisionedNodeCount > 1) {
      return `${garden.provisionedNodeCount} nodes · never`;
    }
    return `${garden.waitingNodeName ?? "Your node"} · never`;
  }
  if (!garden.lastContactAt) return "Last contact time unavailable";
  if (garden.noContact || garden.historical) {
    return `Last seen ${formatRelativeTime(garden.lastContactAt)}`;
  }
  return `Updated ${formatRelativeTime(garden.lastContactAt)}`;
}
